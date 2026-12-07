"""Reader for Solibri SMC files that store the project as a Java object stream.

Layout (observed in Solibri Office SMC files):

    TEST.smc (ZIP)
      ├─ TEST.smc        Java serialization stream (starts with AC ED 00 05)
      └─ com.solibri...  plugin data

The stream's root object is a ``com.solibri.sae.solibri.construction.SModel``
(the federated project). Every submodel is also an ``SModel`` with:

* ``shortName``            'A', 'B', ... (Solibri's short model code)
* ``externalFiles``        HashMap {'IFC': ExternalFile(file=<path of the source IFC>)}
* ``coordinateSystem``     CoordinateSystem(matrix=double[16] or null)
                           row-major 4x4, translation in millimetres; null = not moved
* ``extensionPropertySupport``  PropertySet 'Additional Data' -> 'Categories' (String[])
                           plus IFC header info (IFC_FILE_NAME, IFC_FILE_SCHEMA, ...)

The IFC files themselves are not inside the SMC; they are referenced by path.
"""

from __future__ import annotations

import io
import ntpath
import os

JAVA_MAGIC = b"\xac\xed\x00\x05"
SMODEL = "com.solibri.sae.solibri.construction.SModel"
SKIP_PACKAGES = ("com.solibri.sae.geometry.",)  # huge and irrelevant here
MM_TO_M = 0.001


def _jv():
    try:
        import javaobj.v2 as jv
        from javaobj.v2.beans import JavaArray, JavaInstance
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "Reading this SMC needs the 'javaobj-py3' package: pip install javaobj-py3"
        ) from exc
    return jv, JavaInstance, JavaArray


def _fields(o):
    out = {}
    for _cd, fd in o.field_data.items():
        for f, v in fd.items():
            out[f.name] = v
    return out


def _annotations(o):
    for ann in o.annotations.values():
        yield from ann


def _str(v):
    return None if v is None else str(v)


def _float(v, JavaInstance):
    if isinstance(v, JavaInstance):  # java.lang.Double
        v = _fields(v).get("value")
    return float(v)


def _walk(root, JavaInstance, JavaArray):
    seen, stack, found = set(), [root], []
    while stack:
        o = stack.pop()
        if id(o) in seen:
            continue
        seen.add(id(o))
        if isinstance(o, JavaInstance):
            name = o.classdesc.name
            if name.startswith(SKIP_PACKAGES):
                continue
            if name == SMODEL:
                found.append(o)
            stack.extend(_fields(o).values())
            for a in _annotations(o):
                stack.append(a)
        elif isinstance(o, (list, tuple, JavaArray)):
            stack.extend(o)
    return found


def _properties(pset, JavaInstance, JavaArray, depth=0):
    """Yield (pset_name, prop_name, value) from a Solibri PropertySet."""
    if depth > 4 or not isinstance(pset, JavaInstance):
        return
    f = _fields(pset)
    own = _str(f.get("name"))
    items = []
    plist = f.get("propertyList")
    if isinstance(plist, JavaInstance):
        items.extend(a for a in _annotations(plist) if isinstance(a, JavaInstance))
    for a in _annotations(pset):
        if isinstance(a, JavaInstance):
            items.append(a)
        elif isinstance(a, (list, JavaArray)):
            items.extend(x for x in a if isinstance(x, JavaInstance))
    for it in items:
        g = _fields(it)
        if "PropertySet" in it.classdesc.name:
            yield from _properties(it, JavaInstance, JavaArray, depth + 1)
        else:
            yield own, _str(g.get("name")), g.get("value")


def _hashmap_items(hm, JavaInstance):
    vals = [a for a in _annotations(hm)
            if not isinstance(a, (bytes, bytearray)) and type(a).__name__ != "BlockData"]
    return list(zip(vals[0::2], vals[1::2]))


def _sort_key(code):
    return (len(code or ""), code or "")


def is_java_smc(path: str) -> str | None:
    """Returns the zip entry holding the Java stream, or None."""
    import zipfile

    if not zipfile.is_zipfile(path):
        with open(path, "rb") as fh:
            return "" if fh.read(4) == JAVA_MAGIC else None
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if info.file_size >= 4:
                with zf.open(info) as fh:
                    if fh.read(4) == JAVA_MAGIC:
                        return info.filename
    return None


def resolve_ifc(stored_path: str | None, search_dirs) -> str | None:
    """Finds the IFC: stored path first, then the same file name in search_dirs."""
    if not stored_path:
        return None
    if os.path.isfile(stored_path):
        return stored_path
    base = ntpath.basename(stored_path)  # handles Windows paths on any OS
    for d in search_dirs:
        if d and os.path.isfile(os.path.join(d, base)):
            return os.path.join(d, base)
    return None


def read_java_smc(path: str, entry: str, model_cls, log=None):
    import zipfile

    jv, JavaInstance, JavaArray = _jv()
    if entry:
        with zipfile.ZipFile(path) as zf:
            data = zf.read(entry)
        root = jv.load(io.BytesIO(data))
    else:
        with open(path, "rb") as fh:
            root = jv.load(fh)
    if log:
        log("SMC stream parsed, collecting models ...")

    smc_dir = os.path.dirname(os.path.abspath(path))
    models = []
    for sm in _walk(root, JavaInstance, JavaArray):
        if sm is root:
            continue
        f = _fields(sm)
        code = _str(f.get("shortName"))

        ifc_path = None
        ext = f.get("externalFiles")
        if isinstance(ext, JavaInstance):
            for key, ef in _hashmap_items(ext, JavaInstance):
                if isinstance(ef, JavaInstance):
                    fe = _fields(ef)
                    fobj = fe.get("file")
                    p = _str(_fields(fobj).get("path")) if isinstance(fobj, JavaInstance) else None
                    if p and (str(key).upper() == "IFC" or p.lower().endswith((".ifc", ".ifczip"))):
                        ifc_path = p
                        break
        if ifc_path is None:
            fobj = f.get("file")
            if isinstance(fobj, JavaInstance):
                ifc_path = _str(_fields(fobj).get("path"))

        matrix = None
        cs = f.get("coordinateSystem")
        if isinstance(cs, JavaInstance):
            arr = _fields(cs).get("matrix")
            if arr is not None and len(arr) == 16:
                vals = [_float(x, JavaInstance) for x in arr]
                matrix = [vals[r * 4:(r + 1) * 4] for r in range(4)]
                for r in range(3):
                    matrix[r][3] *= MM_TO_M

        categories, schema, ifc_name = [], None, None
        for pset, prop, value in _properties(f.get("extensionPropertySupport"), JavaInstance, JavaArray):
            if prop == "Categories" and value is not None:
                categories = [str(v) for v in value] if isinstance(value, (list, JavaArray)) else [str(value)]
            elif prop == "SCHEMA_NAME":
                schema = _str(value)
            elif pset == "IFC_FILE_NAME" and prop == "NAME":
                ifc_name = _str(value)

        name = os.path.splitext(ntpath.basename(ifc_path))[0] if ifc_path else (code or "model")
        m = model_cls(
            name=name,
            group=[categories[0]] if categories else [],
            external_path=resolve_ifc(ifc_path, [smc_dir]),
            original_path=ifc_path,
        )
        m.short_name = code
        m.categories = categories
        m.schema = schema
        m.ifc_header_name = ifc_name
        if matrix is not None:
            m.matrix = matrix
            m.transform_source = "Solibri"
        else:
            m.transform_source = "Solibri (not moved)"
        models.append(m)

    models.sort(key=lambda m: (m.group, _sort_key(m.short_name)))
    return models
