"""Merge several IFC models into one IFC, applying a per-model placement.

Placement: every root ``IfcLocalPlacement`` (PlacementRelTo = None) of a
model is made relative to a new placement holding the Solibri transformation.
The model's own coordinates are therefore untouched; the whole model is moved
as one block.
"""

from __future__ import annotations

import os
import tempfile

import ifcopenshell
import ifcopenshell.guid
import ifcopenshell.util.unit

from smc_reader import SmcModel, extract_ifc_bytes, is_identity


class MergeError(Exception):
    pass


def open_model(model: SmcModel, smc_path: str) -> ifcopenshell.file:
    if model.external_path:
        return ifcopenshell.open(model.external_path)
    if model.entry:
        data, ext = extract_ifc_bytes(smc_path, model.entry)
        fd, tmp = tempfile.mkstemp(suffix=ext)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            return ifcopenshell.open(tmp)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    raise MergeError(f"No IFC source for model '{model.name}'")


def apply_transform(f: ifcopenshell.file, matrix, unit_scale: float | None = None):
    """Move all root placements of f by `matrix` (translation in metres)."""
    if is_identity(matrix):
        return
    if unit_scale is None:
        unit_scale = ifcopenshell.util.unit.calculate_unit_scale(f)  # file unit -> m
    m = matrix
    tx, ty, tz = (m[0][3] / unit_scale, m[1][3] / unit_scale, m[2][3] / unit_scale)
    loc = f.createIfcCartesianPoint((float(tx), float(ty), float(tz)))
    axis = f.createIfcDirection((float(m[0][2]), float(m[1][2]), float(m[2][2])))
    ref = f.createIfcDirection((float(m[0][0]), float(m[1][0]), float(m[2][0])))
    parent = f.createIfcLocalPlacement(None, f.createIfcAxis2Placement3D(loc, axis, ref))
    for lp in f.by_type("IfcLocalPlacement"):
        if lp.PlacementRelTo is None and lp != parent:
            lp.PlacementRelTo = parent


def _length_scale(f):
    return ifcopenshell.util.unit.calculate_unit_scale(f)


def merge(models: list[SmcModel], smc_path: str, out_path: str, log=print,
          translation_unit_m: float = 1.0):
    """translation_unit_m: size of one SMC translation unit in metres (1.0 = m, 0.001 = mm)."""
    if not models:
        raise MergeError("No models selected")

    target = None
    project = None
    target_scale = None
    keep_alive = []  # ifcopenshell's add() cache can mix up freed source files
    for i, model in enumerate(models, 1):
        log(f"[{i}/{len(models)}] {model.name}: opening ...")
        src = open_model(model, smc_path)
        if target is None:
            target = ifcopenshell.file(schema=src.schema)
            target_scale = _length_scale(src)
        elif src.schema != target.schema:
            log(f"  ! schema {src.schema} differs from {target.schema} - model skipped")
            continue
        scale = _length_scale(src)
        if abs(scale - target_scale) > 1e-12:
            log(f"  ! length unit differs ({scale} m vs {target_scale} m); "
                "geometry is not rescaled")

        matrix = [row[:] for row in model.matrix]
        for r in range(3):
            matrix[r][3] *= translation_unit_m
        apply_transform(src, matrix, scale)

        log(f"  copying {len(list(src))} entities ...")
        for el in src:
            target.add(el)

        # unify projects: everything under the first IfcProject
        projects = target.by_type("IfcProject")
        if project is None:
            project = projects[0] if projects else None
        for other in projects:
            if other == project:
                continue
            for rel in list(target.get_inverse(other)):
                for attr in ("RelatingObject", "RelatingContext", "RelatingDefinition"):
                    if hasattr(rel, attr) and getattr(rel, attr) == other:
                        setattr(rel, attr, project)
                for attr in ("RelatedObjects", "RelatedDefinitions"):
                    if hasattr(rel, attr) and other in (getattr(rel, attr) or ()):
                        vals = [project if v == other else v for v in getattr(rel, attr)]
                        setattr(rel, attr, list(dict.fromkeys(vals)))
            target.remove(other)
        keep_alive.append(src)

    _fix_duplicate_guids(target, log)
    log(f"Writing {out_path} ...")
    target.write(out_path)
    log("Done.")


def _fix_duplicate_guids(f, log):
    seen = set()
    fixed = 0
    for el in f.by_type("IfcRoot"):
        if el.GlobalId in seen:
            el.GlobalId = ifcopenshell.guid.new()
            fixed += 1
        seen.add(el.GlobalId)
    if fixed:
        log(f"  {fixed} duplicate GlobalIds replaced")
