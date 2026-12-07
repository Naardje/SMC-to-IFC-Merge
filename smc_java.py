"""Reader for Solibri SMC files that store the project as a Java object stream.

Layout (observed in Solibri Office SMC files):

    TEST.smc (ZIP)
      ├─ TEST.smc        Java serialization stream (starts with AC ED 00 05)
      └─ com.solibri...  plugin data

The stream holds the complete federated model: no separate IFC files are needed.
The root object is a ``com.solibri.sae.solibri.construction.SModel`` (the
federation). Every submodel is also an ``SModel`` with:

* ``shortName``            'A', 'B', ... (Solibri's short model code)
* ``externalFiles``        {'IFC': ExternalFile(file=<path of the IFC it came from>)}
* ``coordinateSystem``     CoordinateSystem(matrix=double[16] or null)
                           row-major 4x4, translation in millimetres; null = not moved.
                           It is the root of the coordinate chain of all the
                           model's objects, so moving a model in Solibri changes it.
* ``extensionPropertySupport``  PropertySet 'Additional Data' -> 'Categories' (String[])
                           plus IFC header info (IFC_FILE_NAME, IFC_FILE_SCHEMA, ...)

The objects themselves (SProject, SSite, SBuildingElementPart, SReinforcingBar,
...) and their geometry are converted to IFC by ``smc_export``.
"""

from __future__ import annotations

import io
import ntpath
import os
import zipfile
from collections import defaultdict

JAVA_MAGIC = b"\xac\xed\x00\x05"
SMODEL = "com.solibri.sae.solibri.construction.SModel"
GEOM_PKG = "com.solibri.sae.geometry."
# relation objects we index (by their 'parent' = owning object)
RELATIONS = {
    "com.solibri.sae.solibri.SContains": "contains",        # spatial element -> children
    "com.solibri.sae.solibri.SDecomposes": "decomposes",    # whole -> parts
    "com.solibri.sae.solibri.SHasGeometry": "geometry",     # object -> geometry items
    "com.solibri.sae.solibri.SVoids": "voids",              # opening -> voided element
    "com.solibri.sae.solibri.SPartiallyVoids": "voids",     # (recess) idem
    "com.solibri.sae.solibri.SFills": "fills",              # door/window -> opening
    "com.solibri.sae.solibri.SDefinesByType": "types",      # type object -> occurrences
}
IS_MAPPED_BY = GEOM_PKG + "IsMappedBy"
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


_, JavaInstance, JavaArray = (None, None, None)
try:  # make the bean classes importable for helpers when javaobj is present
    _, JavaInstance, JavaArray = _jv()
except ImportError:  # pragma: no cover
    pass


# --------------------------------------------------------------------------- #
#  small accessors for javaobj beans
# --------------------------------------------------------------------------- #
def fields(o) -> dict:
    out = {}
    for _cd, fd in o.field_data.items():
        for f, v in fd.items():
            out[f.name] = v
    return out


def get(o, name, default=None):
    if not isinstance(o, JavaInstance):
        return default
    for _cd, fd in o.field_data.items():
        for f, v in fd.items():
            if f.name == name:
                return v
    return default


def annotations(o):
    for ann in o.annotations.values():
        for a in ann:
            if type(a).__name__ != "BlockData" and not isinstance(a, (bytes, bytearray)):
                yield a


def cls(o) -> str:
    return o.classdesc.name if isinstance(o, JavaInstance) else ""


def short_cls(o) -> str:
    return cls(o).rsplit(".", 1)[-1]


def jstr(v):
    return None if v is None else str(v)


def num(v):
    """Python number from a primitive or a boxed java.lang.Double/Integer."""
    if isinstance(v, JavaInstance):
        v = get(v, "value")
    return None if v is None else float(v)


def prop_value(p):
    """Value of a redox *Property (StringProperty, DoubleProperty, ...)."""
    if not isinstance(p, JavaInstance):
        return p
    v = get(p, "value")
    if isinstance(v, JavaInstance) and short_cls(v) in ("Double", "Integer", "Long", "Float", "Boolean"):
        return get(v, "value")
    return v


def jlist(v) -> list:
    """Items of a java.util.Vector / ArrayList / Arrays$ArrayList / array."""
    if v is None:
        return []
    if isinstance(v, (list, tuple, JavaArray)):
        return [x for x in v if x is not None]
    if isinstance(v, JavaInstance):
        f = fields(v)
        if "elementData" in f:  # Vector
            n = int(f.get("elementCount") or 0)
            return [x for x in list(f["elementData"] or [])[:n] if x is not None]
        if "a" in f:  # Arrays$ArrayList
            return [x for x in (f["a"] or []) if x is not None]
        return [a for a in annotations(v) if a is not None]  # ArrayList
    return []


def hashmap_items(hm):
    vals = list(annotations(hm))
    return list(zip(vals[0::2], vals[1::2]))


def matrix16(arr):
    """double[16] (row-major) -> 4x4 list, or None."""
    if arr is None:
        return None
    vals = [num(x) for x in arr]
    if len(vals) != 16:
        return None
    return [vals[r * 4:(r + 1) * 4] for r in range(4)]


def tm_matrix(tm):
    """com.solibri.sae.geometry.TransformationMatrix -> 4x4 list, or None."""
    if not isinstance(tm, JavaInstance):
        return None
    for a in annotations(tm):
        if isinstance(a, (list, JavaArray)) and len(a) == 16:
            return matrix16(a)
    return None


def properties(pset, depth=0):
    """Yield (pset_name, property_object) pairs from a Solibri PropertySet tree."""
    if depth > 4 or not isinstance(pset, JavaInstance):
        return
    own = jstr(get(pset, "name"))
    for it in jlist(get(pset, "propertyList")):
        if not isinstance(it, JavaInstance):
            continue
        if short_cls(it) == "PropertySet":
            yield from properties(it, depth + 1)
        else:
            yield own, it


def property_sets(obj):
    """{pset_name: [property objects]} for an object's extensionPropertySupport."""
    out = defaultdict(list)
    for pset_name, p in properties(get(obj, "extensionPropertySupport")):
        out[pset_name].append(p)
    return out


# --------------------------------------------------------------------------- #
#  document
# --------------------------------------------------------------------------- #
class _ProgressReader(io.BytesIO):
    """A BytesIO that reports how far it has been read."""

    def __init__(self, data: bytes, progress, start=0.0, span=1.0):
        super().__init__(data)
        self._total = max(len(data), 1)
        self._progress, self._start, self._span = progress, start, span
        self._last = -1.0

    def read(self, n=-1):
        data = super().read(n)
        if self._progress is not None:
            frac = self.tell() / self._total
            if frac - self._last >= 0.005 or frac >= 1.0:
                self._last = frac
                self._progress(self._start + self._span * frac)
        return data


class SmcDocument:
    """A parsed Java-stream SMC with indexes for relations and mapped geometry.

    progress: optional callback(fraction 0..1).
    """

    def __init__(self, path: str, entry: str, progress=None):
        jv, _, _ = _jv()
        if entry:
            with zipfile.ZipFile(path) as zf:
                data = zf.read(entry)
        else:
            with open(path, "rb") as fh:
                data = fh.read()
        # parsing takes ~95% of the time, indexing the rest
        self.root = jv.load(_ProgressReader(data, progress, 0.0, 0.95))
        del data
        self._progress = progress
        self.path = path
        self.smodels = []
        self.relations = defaultdict(lambda: defaultdict(list))  # kind -> id(parent) -> [objs]
        self.owners = defaultdict(dict)  # kind -> id(parent) -> parent object
        self.mapped_source = {}  # id(MappedGeometry) -> source geometry
        self._index()

    def _index(self):
        seen, stack = set(), [self.root]
        expected = 250_000  # rough number of non-geometry objects; only for the progress bar
        while stack:
            if self._progress and len(seen) % 5000 == 0:
                self._progress(0.95 + 0.05 * min(len(seen) / expected, 0.99))
            o = stack.pop()
            if id(o) in seen:
                continue
            seen.add(id(o))
            if isinstance(o, JavaInstance):
                name = o.classdesc.name
                if name == IS_MAPPED_BY:
                    src = get(o, "parent")
                    for mg in jlist(get(o, "value")):
                        self.mapped_source[id(mg)] = src
                    continue
                if name.startswith(GEOM_PKG):
                    continue  # geometry is reached on demand from the elements
                if name == SMODEL:
                    self.smodels.append(o)
                kind = RELATIONS.get(name)
                if kind:
                    parent = get(o, "parent")
                    if parent is not None:
                        self.relations[kind][id(parent)].extend(jlist(get(o, "value")))
                        self.owners[kind][id(parent)] = parent
                for v in fields(o).values():
                    stack.append(v)
                stack.extend(annotations(o))
            elif isinstance(o, (list, tuple, JavaArray)):
                stack.extend(o)

    def related(self, kind, obj):
        return self.relations[kind].get(id(obj), [])

    def owners_of(self, kind):
        """All objects that own at least one relation of this kind."""
        return list(self.owners[kind].values())


# --------------------------------------------------------------------------- #
#  model list
# --------------------------------------------------------------------------- #
def _sort_key(code):
    return (len(code or ""), code or "")


def is_java_smc(path: str) -> str | None:
    """Returns the zip entry holding the Java stream ('' if the file itself is one), or None."""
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
    """Finds an IFC: stored path first, then the same file name in search_dirs."""
    if not stored_path:
        return None
    if os.path.isfile(stored_path):
        return stored_path
    base = ntpath.basename(stored_path)  # handles Windows paths on any OS
    for d in search_dirs:
        if d and os.path.isfile(os.path.join(d, base)):
            return os.path.join(d, base)
    return None


def read_java_smc(path: str, entry: str, model_cls, log=None, progress=None):
    doc = SmcDocument(path, entry, progress=progress)
    if progress:
        progress(1.0)
    if log:
        log("SMC stream parsed, collecting models ...")

    models = []
    for sm in doc.smodels:
        if sm is doc.root:
            continue
        code = jstr(get(sm, "shortName"))

        ifc_path = None
        ext = get(sm, "externalFiles")
        if isinstance(ext, JavaInstance):
            for key, ef in hashmap_items(ext):
                p = jstr(get(get(ef, "file"), "path"))
                if p and (str(key).upper() == "IFC" or p.lower().endswith((".ifc", ".ifczip"))):
                    ifc_path = p
                    break
        if ifc_path is None:
            ifc_path = jstr(get(get(sm, "file"), "path"))

        cs = get(sm, "coordinateSystem")
        matrix = matrix16(get(cs, "matrix"))

        categories, schema, ifc_name = [], None, None
        for pset, p in properties(get(sm, "extensionPropertySupport")):
            pname, value = jstr(get(p, "name")), get(p, "value")
            if pname == "Categories" and value is not None:
                categories = ([str(v) for v in value] if isinstance(value, (list, JavaArray))
                              else [str(value)])
            elif pname == "SCHEMA_NAME":
                schema = jstr(value)
            elif pset == "IFC_FILE_NAME" and pname == "NAME":
                ifc_name = jstr(value)

        name = os.path.splitext(ntpath.basename(ifc_path))[0] if ifc_path else (code or "model")
        m = model_cls(name=name, group=[categories[0]] if categories else [],
                      original_path=ifc_path)
        m.short_name = code
        m.categories = categories
        m.schema = schema
        m.ifc_header_name = ifc_name
        m.doc = doc
        m.smodel = sm
        if matrix is not None:
            m.matrix = [row[:] for row in matrix]
            for r in range(3):
                m.matrix[r][3] *= MM_TO_M
            m.transform_source = "Solibri"
        else:
            m.transform_source = "Solibri (not moved)"
        models.append(m)

    models.sort(key=lambda m: (m.group, _sort_key(m.short_name)))
    return models
