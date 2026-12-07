"""Reading Solibri .smc files.

The SMC format is not publicly documented. In practice an SMC is a ZIP
container. This module reads it on a best-effort basis:

* every embedded IFC payload (.ifc / .ifczip / an entry that starts with
  ``ISO-10303-21``) becomes a submodel;
* XML/text metadata is searched for the model's name, the original file path
  and a placement (4x4 matrix, translation and/or rotation);
* paths to external .ifc files mentioned in the metadata are also offered as
  models when the IFC itself is not embedded.

The positions found are shown in the GUI and can always be edited there by hand.
``inspect_smc`` writes a report of the contents so the reader can be tuned to
the exact SMC version.
"""

from __future__ import annotations

import io
import math
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

IFC_MAGIC = b"ISO-10303-21"
IFC_EXT = (".ifc", ".ifczip", ".ifcxml")
TEXT_EXT = (".xml", ".txt", ".properties", ".json", ".ini", ".cfg", ".smcinfo")

TRANSFORM_WORDS = re.compile(
    r"transform|matrix|placement|location|offset|translation|position|origin|"
    r"rotation|angle|move|shift|elevation",
    re.I,
)
NUMBER = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


def identity():
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def matrix_from_xyz_rz(x=0.0, y=0.0, z=0.0, rz_deg=0.0):
    a = math.radians(rz_deg)
    c, s = math.cos(a), math.sin(a)
    return [
        [c, -s, 0.0, x],
        [s, c, 0.0, y],
        [0.0, 0.0, 1.0, z],
        [0.0, 0.0, 0.0, 1.0],
    ]


def xyz_rz_from_matrix(m):
    """Summary for the GUI (exact only for rotation about Z)."""
    return m[0][3], m[1][3], m[2][3], math.degrees(math.atan2(m[1][0], m[0][0]))


def is_identity(m, tol=1e-9):
    i = identity()
    return all(abs(m[r][c] - i[r][c]) < tol for r in range(4) for c in range(4))


@dataclass
class SmcModel:
    name: str
    group: list[str] = field(default_factory=list)  # tree path (folders)
    entry: str | None = None  # path inside the SMC zip
    external_path: str | None = None  # IFC on disk
    original_path: str | None = None  # original file name according to metadata
    matrix: list = field(default_factory=identity)  # 4x4, translation in metres
    transform_source: str = "none (identity)"
    short_name: str | None = None  # Solibri short code ('A', 'B', ...)
    categories: list[str] = field(default_factory=list)
    schema: str | None = None
    ifc_header_name: str | None = None
    doc: object = field(default=None, repr=False, compare=False)  # SmcDocument (Java SMC)
    smodel: object = field(default=None, repr=False, compare=False)  # its SModel object

    @property
    def source_label(self):
        if self.external_path:
            return self.external_path
        if self.smodel is not None:
            return "in SMC"
        if self.entry:
            return f"in SMC: {self.entry}"
        return "(not found - choose IFC)"


class SmcError(Exception):
    pass


# --------------------------------------------------------------------------- #
#  helpers
# --------------------------------------------------------------------------- #
def _peek(zf: zipfile.ZipFile, info: zipfile.ZipInfo, n=4096) -> bytes:
    with zf.open(info) as fh:
        return fh.read(n)


def _is_ifc_payload(zf, info) -> bool:
    low = info.filename.lower()
    if low.endswith(IFC_EXT):
        return True
    if info.is_dir() or info.file_size < 20:
        return False
    head = _peek(zf, info, 64).lstrip(b"\xef\xbb\xbf \r\n\t")
    if head.startswith(IFC_MAGIC):
        return True
    # nested zip (ifczip without extension)
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(zf.read(info))) as inner:
                return any(n.lower().endswith(".ifc") for n in inner.namelist())
        except zipfile.BadZipFile:
            return False
    return False


def _is_text(zf, info) -> bool:
    if info.is_dir():
        return False
    if info.filename.lower().endswith(TEXT_EXT):
        return True
    head = _peek(zf, info, 512)
    if not head:
        return False
    if head.lstrip().startswith((b"<?xml", b"<", b"{")):
        return True
    printable = sum(32 <= b < 127 or b in (9, 10, 13) for b in head)
    return printable / len(head) > 0.95


def _ifc_header_name(data: bytes) -> str | None:
    m = re.search(rb"FILE_NAME\s*\(\s*'([^']*)'", data[:20000])
    if m and m.group(1).strip():
        return os.path.basename(m.group(1).decode("latin-1").replace("\\", "/"))
    return None


def _numbers(text):
    return [float(x) for x in NUMBER.findall(text or "")]


def _matrix_from_numbers(nums, tag=""):
    """Interpret a series of numbers as a placement. Returns (matrix, description) or None."""
    t = tag.lower()
    if len(nums) == 16:
        m = [nums[i * 4:(i + 1) * 4] for i in range(4)]
        # column-major (Java3D/OpenGL style): translation in the last row
        if abs(m[3][3] - 1) < 1e-9 and any(abs(v) > 1e-12 for v in m[3][:3]) and all(
            abs(m[r][3]) < 1e-12 for r in range(3)
        ):
            m = [list(col) for col in zip(*m)]
        return m, "4x4 matrix"
    if len(nums) == 12:
        m = [nums[i * 4:(i + 1) * 4] for i in range(3)] + [[0, 0, 0, 1]]
        return m, "3x4 matrix"
    if len(nums) in (2, 3) and re.search(r"rot|angle", t) is None:
        x, y = nums[0], nums[1]
        z = nums[2] if len(nums) == 3 else 0.0
        return matrix_from_xyz_rz(x, y, z), "translation"
    if len(nums) == 1 and re.search(r"rot|angle", t):
        v = nums[0]
        deg = math.degrees(v) if abs(v) <= 2 * math.pi + 1e-9 and "deg" not in t else v
        return matrix_from_xyz_rz(rz_deg=deg), "rotation"
    return None


def _matmul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def _transform_from_element(el):
    """Look for placement information in an XML subtree."""
    found = []
    for sub in el.iter():
        tag = sub.tag.split("}")[-1]
        cands = []
        if TRANSFORM_WORDS.search(tag):
            text = " ".join(
                [sub.text or ""] + [v for v in sub.attrib.values()]
            ).strip()
            # child elements x/y/z/m00..m33?
            kids = {k.tag.split("}")[-1].lower(): k.text for k in sub}
            if not _numbers(text) and kids:
                text = " ".join(v or "" for v in kids.values())
            cands.append((tag, text))
        for k, v in sub.attrib.items():
            if TRANSFORM_WORDS.search(k):
                cands.append((k, v))
        # separate x/y/z attributes
        low = {k.lower(): v for k, v in sub.attrib.items()}
        if {"x", "y"} <= low.keys():
            cands.append((tag, f"{low['x']} {low['y']} {low.get('z', '0')}"))
        for name, text in cands:
            res = _matrix_from_numbers(_numbers(text), name)
            if res:
                found.append((name, res))
    if not found:
        return None
    # prefer a full matrix; otherwise combine translation and rotation
    for name, (m, kind) in found:
        if "matrix" in kind:
            return m, f"auto: {kind} <{name}> (verify!)"
    m = identity()
    parts = []
    for name, (mm, kind) in found:
        if kind == "rotation":
            m = _matmul(m, mm)
            parts.append(f"{kind} <{name}>")
            break
    for name, (mm, kind) in found:
        if kind == "translation":
            m[0][3], m[1][3], m[2][3] = mm[0][3], mm[1][3], mm[2][3]
            parts.append(f"{kind} <{name}>")
            break
    return m, "auto: " + ", ".join(parts) + " (verify!)"


def _xml_name(el):
    for key in ("name", "Name", "label", "displayName", "title"):
        if el.get(key):
            return el.get(key)
    for child in el:
        if child.tag.split("}")[-1].lower() in ("name", "label", "displayname", "title"):
            if child.text and child.text.strip():
                return child.text.strip()
    return None


# --------------------------------------------------------------------------- #
#  public API
# --------------------------------------------------------------------------- #
def read_smc(path: str, log=None, progress=None) -> list[SmcModel]:
    from smc_java import is_java_smc, read_java_smc

    entry = is_java_smc(path)
    if entry is not None:
        return read_java_smc(path, entry, SmcModel, log=log, progress=progress)
    return _read_zip_smc(path)


def relocate_ifcs(models: list[SmcModel], folder: str) -> int:
    """Look for missing IFCs (by original file name) in `folder`. Returns count found."""
    from smc_java import resolve_ifc

    found = 0
    for m in models:
        if m.entry or (m.external_path and os.path.isfile(m.external_path)):
            continue
        p = resolve_ifc(m.original_path, [folder])
        if p:
            m.external_path = p
            found += 1
    return found


def _read_zip_smc(path: str) -> list[SmcModel]:
    if not zipfile.is_zipfile(path):
        raise SmcError(
            "This SMC file is not a ZIP container; this format is not recognised "
            "(yet). Use 'Inspect SMC' and share the report."
        )
    smc_dir = os.path.dirname(os.path.abspath(path))
    models: list[SmcModel] = []
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        payloads = [i for i in infos if not i.is_dir() and _is_ifc_payload(zf, i)]
        texts = [i for i in infos if i not in payloads and _is_text(zf, i)]

        xml_roots = []
        for info in texts:
            data = zf.read(info)
            try:
                xml_roots.append((info.filename, ET.fromstring(data)))
            except ET.ParseError:
                pass

        for info in payloads:
            head = _peek(zf, info, 20000)
            stem = os.path.splitext(os.path.basename(info.filename))[0]
            orig = _ifc_header_name(head)
            group = [p for p in os.path.dirname(info.filename).split("/") if p]
            m = SmcModel(name=stem, group=group, entry=info.filename, original_path=orig)
            _attach_metadata(m, xml_roots, keys={stem, os.path.basename(info.filename)}
                             | ({os.path.splitext(orig)[0], orig} if orig else set()))
            models.append(m)

        # external IFC references in the metadata (when the IFC is not embedded)
        known = {(m.original_path or "").lower() for m in models} | {
            os.path.basename(m.entry).lower() for m in models if m.entry}
        for fname, root in xml_roots:
            for el in root.iter():
                vals = [el.text or ""] + list(el.attrib.values())
                for v in vals:
                    v = v.strip()
                    if not v.lower().endswith(IFC_EXT) or len(v) > 1000:
                        continue
                    base = os.path.basename(v.replace("\\", "/"))
                    if base.lower() in known:
                        continue
                    known.add(base.lower())
                    ext = v if os.path.isfile(v) else os.path.join(smc_dir, base)
                    m = SmcModel(
                        name=_xml_name(el) or os.path.splitext(base)[0],
                        group=["External references"],
                        external_path=ext if os.path.isfile(ext) else None,
                        original_path=v,
                    )
                    _attach_metadata(m, xml_roots, keys={base, os.path.splitext(base)[0]})
                    models.append(m)
    return models


def _attach_metadata(model: SmcModel, xml_roots, keys):
    keys = {k.lower() for k in keys if k}
    for _fname, root in xml_roots:
        parent_of = {c: p for p in root.iter() for c in p}
        for el in root.iter():
            vals = [el.text or ""] + list(el.attrib.values())
            if not any(v.strip().lower() in keys or
                       os.path.basename(v.strip().replace("\\", "/")).lower() in keys
                       for v in vals if v):
                continue
            # climb up to the element that also holds a placement
            node = el
            name = None
            for _ in range(4):
                name = name or _xml_name(node)
                res = _transform_from_element(node)
                if res:
                    model.matrix, model.transform_source = res
                    model.name = _xml_name(node) or name or model.name
                    return
                # stop at the model's own (named) element, so we never
                # pick up a placement that belongs to a sibling model
                if name or node not in parent_of:
                    break
                node = parent_of[node]
            if name:
                model.name = name


def extract_ifc_bytes(smc_path: str, entry: str) -> tuple[bytes, str]:
    """Returns (data, extension) for an embedded model."""
    with zipfile.ZipFile(smc_path) as zf:
        data = zf.read(entry)
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as inner:
            name = next(n for n in inner.namelist() if n.lower().endswith(".ifc"))
            return inner.read(name), ".ifc"
    if entry.lower().endswith(".ifcxml"):
        return data, ".ifcxml"
    return data, ".ifc"


def inspect_smc(path: str, max_snippet=1500) -> str:
    out = [f"SMC inspection: {path}", f"Size: {os.path.getsize(path):,} bytes", ""]
    if not zipfile.is_zipfile(path):
        with open(path, "rb") as fh:
            head = fh.read(256)
        out.append("NOT A ZIP. First bytes (hex):")
        out.append(head.hex(" "))
        out.append(repr(head))
        return "\n".join(out)
    with zipfile.ZipFile(path) as zf:
        out.append("== Contents ==")
        for info in zf.infolist():
            kind = ""
            if not info.is_dir():
                if _is_ifc_payload(zf, info):
                    kind = "IFC"
                elif _is_text(zf, info):
                    kind = "text"
                else:
                    kind = "binary " + _peek(zf, info, 8).hex(" ")
            out.append(f"{info.file_size:>12,}  {kind:<28} {info.filename}")
        out.append("")
        out.append("== Text files (snippets / lines with placement keywords) ==")
        for info in zf.infolist():
            if (info.is_dir() or info.file_size > 5_000_000 or _is_ifc_payload(zf, info)
                    or not _is_text(zf, info)):
                continue
            text = zf.read(info).decode("utf-8", "replace")
            out.append(f"--- {info.filename} ---")
            out.append(text[:max_snippet])
            hits = [ln.strip() for ln in text.splitlines() if TRANSFORM_WORDS.search(ln)]
            if hits:
                out.append(f"  [{len(hits)} lines with placement keywords, max 50:]")
                out.extend("  " + h[:300] for h in hits[:50])
            out.append("")
        out.append("== Models found ==")
    try:
        for m in read_smc(path):
            x, y, z, rz = xyz_rz_from_matrix(m.matrix)
            out.append(f"[{m.short_name or '-'}] {'/'.join(m.group + [m.name])}: {m.source_label}")
            out.append(f"      original path: {m.original_path}  schema: {m.schema}")
            out.append(f"      pos (m)=({x:.3f},{y:.3f},{z:.3f}) rz={rz:.3f}  [{m.transform_source}]")
            out.append("      matrix: " + " | ".join(" ".join(f"{v:.6g}" for v in row) for row in m.matrix))
    except Exception as exc:  # noqa: BLE001
        out.append(f"Error: {exc}")
    return "\n".join(out)
