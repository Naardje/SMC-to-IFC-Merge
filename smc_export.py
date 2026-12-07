"""Write selected models of a Java-stream SMC as one IFC file.

Everything comes from the SMC itself (no source IFC files needed):

* spatial structure  SProject -> SSite -> SBuilding -> SBuildingStorey (SContains)
* elements           contained in storeys, decomposed into parts (SDecomposes)
* attributes         uniqueId (GlobalId), label (Name), objectType, bimToolId (Tag), ...
* property sets      extensionPropertySupport (BaseQuantities -> IfcElementQuantity)
* materials, types, colours
* geometry           Extrusion (parametric/arbitrary profile), swept rebars,
                     CSG differences with (bounded) half spaces, mapped geometry,
                     boundary representations

Coordinates: every CoordinateSystem has a local matrix (row-major 4x4, mm, null
= identity) and a parent ('origin'). The chain of every object ends at its
submodel's CoordinateSystem, which holds the move/rotation done in Solibri, so
the exported positions are the ones shown in Solibri.
"""

from __future__ import annotations

import math
import time

import numpy as np
import ifcopenshell
import ifcopenshell.guid

from smc_java import (annotations, get, jlist, jstr, matrix16, num, prop_value,
                      property_sets, short_cls, tm_matrix)

M_TO_MM = 1000.0
IDENTITY = np.eye(4)

# Solibri ParametricProfileTypes ordinals that were identified
PROFILE_RECTANGLE = 7   # params: XDim, YDim
PROFILE_CIRCLE = 10     # params: Radius
PROFILE_STEPPED = 16    # params: YDim, XDim, TopXDim, LeftHeight, RightHeight, ..., TopXOffset (index 9)
PROFILE_L = 17          # params: YDim, XDim, LegXDim, LegYDim
# orientation of the L-shaped / stepped outlines: (mirror x, mirror y, swap heights).
# Determined on a sample project: these are the only orientations for which the
# precast slabs of every storey fit together without overlapping.
L_VARIANT = (False, False, False)
STEPPED_VARIANT = (False, True, False)

SKIP_PSETS = {"Ifc Dimensions", "Additional Data"}  # Solibri-derived, written as attributes
QUANTITY_PSETS = {"BaseQuantities"}
QUANTITY_TYPES = {
    "IFCLENGTHMEASURE": ("IfcQuantityLength", "LengthValue"),
    "IFCPOSITIVELENGTHMEASURE": ("IfcQuantityLength", "LengthValue"),
    "IFCAREAMEASURE": ("IfcQuantityArea", "AreaValue"),
    "IFCVOLUMEMEASURE": ("IfcQuantityVolume", "VolumeValue"),
    "IFCMASSMEASURE": ("IfcQuantityWeight", "WeightValue"),
    "IFCCOUNTMEASURE": ("IfcQuantityCount", "CountValue"),
}


class ExportError(Exception):
    pass


# --------------------------------------------------------------------------- #
#  matrix helpers
# --------------------------------------------------------------------------- #
def _np(m):
    return IDENTITY.copy() if m is None else np.array(m, dtype=float)


def _translate(p):
    t = np.eye(4)
    t[:3, 3] = p
    return t


def _point(p):
    return np.array([num(get(p, "x")) or 0.0, num(get(p, "y")) or 0.0, num(get(p, "z")) or 0.0])


def _apply(t, p):
    return (t @ np.append(p, 1.0))[:3]


def _rotate(t, v):
    return t[:3, :3] @ v


def _unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def _perpendicular(v):
    a = np.array([1.0, 0, 0]) if abs(v[0]) < 0.9 else np.array([0, 1.0, 0])
    return _unit(np.cross(v, a))


def _orthonormal(t):
    """Remove scaling/shear from a placement matrix (IFC placements are rigid)."""
    out = t.copy()
    x = _unit(t[:3, 0])
    z = _unit(np.cross(x, t[:3, 1]))
    y = np.cross(z, x)
    out[:3, 0], out[:3, 1], out[:3, 2] = x, y, z
    return out


# --------------------------------------------------------------------------- #
#  exporter
# --------------------------------------------------------------------------- #
class Exporter:
    def __init__(self, schema="IFC4", log=print, progress=None):
        self.schema = schema
        self.log = log
        self.progress = progress
        self.f = ifcopenshell.file(schema=schema)
        self.s = ifcopenshell.ifcopenshell_wrapper.schema_by_name(schema)
        self.guids = set()
        self.world_cache = {}
        self.model_override = {}  # id(model CoordinateSystem) -> 4x4 (mm)
        self.styles = {}
        self.materials = {}
        self.material_rels = {}
        self.types = {}
        self.type_rels = {}
        self.warnings = {}
        self._entity_names = {d.name().upper(): d.name() for d in self.s.declarations()}
        self._setup()

    # ---------------------------------------------------------------- basics
    def warn(self, key, msg):
        if key not in self.warnings:
            self.warnings[key] = 0
            self.log("  ! " + msg)
        self.warnings[key] += 1

    def has_entity(self, name):
        return name.upper() in self._entity_names

    def entity_name(self, name):
        return self._entity_names.get(name.upper())

    def guid(self, uid=None):
        g = jstr(uid)
        if not g or len(g) != 22 or g in self.guids:
            g = ifcopenshell.guid.new()
            while g in self.guids:
                g = ifcopenshell.guid.new()
        self.guids.add(g)
        return g

    def root(self, ifc_class, uid=None, **attrs):
        if self.schema == "IFC2X3":
            attrs.setdefault("OwnerHistory", self.owner_history)
        return self.f.create_entity(ifc_class, GlobalId=self.guid(uid), **attrs)

    def _setup(self):
        f = self.f
        self.owner_history = None
        if self.schema == "IFC2X3":
            person = f.createIfcPerson(None, None, "")
            org = f.createIfcOrganization(None, "SMC to IFC Merge")
            po = f.createIfcPersonAndOrganization(person, org)
            app = f.createIfcApplication(org, "1.0", "SMC to IFC Merge", "SMC2IFC")
            self.owner_history = f.createIfcOwnerHistory(po, app, None, "ADDED", None, None,
                                                         None, int(time.time()))
        self.origin = f.createIfcCartesianPoint((0.0, 0.0, 0.0))
        self.zdir = f.createIfcDirection((0.0, 0.0, 1.0))
        self.xdir = f.createIfcDirection((1.0, 0.0, 0.0))
        world = f.createIfcAxis2Placement3D(self.origin, self.zdir, self.xdir)
        self.context = f.createIfcGeometricRepresentationContext(None, "Model", 3, 1.0e-5, world, None)
        self.body = f.createIfcGeometricRepresentationSubContext(
            "Body", "Model", None, None, None, None, self.context, None, "MODEL_VIEW", None)
        units = [
            f.createIfcSIUnit(None, "LENGTHUNIT", "MILLI", "METRE"),
            f.createIfcSIUnit(None, "AREAUNIT", None, "SQUARE_METRE"),
            f.createIfcSIUnit(None, "VOLUMEUNIT", None, "CUBIC_METRE"),
            f.createIfcSIUnit(None, "MASSUNIT", "KILO", "GRAM"),
            f.createIfcSIUnit(None, "PLANEANGLEUNIT", None, "RADIAN"),
        ]
        self.units = f.createIfcUnitAssignment(units)

    # ------------------------------------------------------------ placement
    def world(self, cs):
        """World matrix (mm) of a Solibri CoordinateSystem."""
        if cs is None:
            return IDENTITY
        key = id(cs)
        if key in self.world_cache:
            return self.world_cache[key]
        chain, node = [], cs
        while node is not None and id(node) not in self.world_cache and len(chain) < 64:
            chain.append(node)
            node = prop_value(get(node, "origin"))
        m = self.world_cache[id(node)] if node is not None and id(node) in self.world_cache else IDENTITY
        for c in reversed(chain):
            local = self.model_override.get(id(c))
            if local is None:
                local = _np(matrix16(get(c, "matrix")))
            m = m @ local
            self.world_cache[id(c)] = m
        return self.world_cache[key]

    def axis3d(self, t):
        t = _orthonormal(t)
        f = self.f
        return f.createIfcAxis2Placement3D(
            f.createIfcCartesianPoint(tuple(float(v) for v in t[:3, 3])),
            f.createIfcDirection(tuple(float(v) for v in t[:3, 2])),
            f.createIfcDirection(tuple(float(v) for v in t[:3, 0])))

    def local_placement(self, t, relative_to=None):
        return self.f.createIfcLocalPlacement(relative_to, self.axis3d(t))

    # -------------------------------------------------------------- geometry
    def emit(self, g, t_el_inv, t_parent):
        """IFC solid for Solibri geometry g. t_parent: frame of the parent geometry
        (in element coordinates). Returns (item, representation type) or (None, None)."""
        frame_cs = prop_value(get(g, "origin"))
        t = t_el_inv @ self.world(frame_cs) if frame_cs is not None else t_parent
        kind = short_cls(g)
        if kind == "Extrusion":
            return self.extrusion(g, t)
        if kind == "CSGSolid":
            return self.csg(g, t_el_inv, t)
        if kind == "MappedGeometry":
            src = self.doc.mapped_source.get(id(g))
            if src is None:
                self.warn("mapped", "mapped geometry without source skipped")
                return None, None
            return self.emit(src, IDENTITY, t)  # source coordinates are relative to the mapping frame
        if kind == "BoundaryRepresentation":
            return self.brep(g, t)
        if kind in ("Halfspace", "BoundedHalfspace"):
            return self.halfspace(g, t), "CSG"
        self.warn("geom:" + kind, f"geometry type {kind} not supported yet - skipped")
        return None, None

    def profile(self, p):
        """(IfcProfileDef, is_circle_radius or None)."""
        f = self.f
        kind = short_cls(p)
        if kind == "ArbitraryProfile":
            outer = [_point(q)[:2] for q in jlist(get(p, "outerCurve"))]
            inners = [[_point(q)[:2] for q in jlist(c)] for c in jlist(get(p, "innerCurves"))]
            return self.polygon_profile(outer, inners), None
        if kind != "ParametricProfile":
            self.warn("prof:" + kind, f"profile type {kind} not supported - skipped")
            return None, None
        ordinal = int(num(get(get(p, "type"), "ordinal")) or -1)
        prm = [num(x) for x in (get(p, "parameters") or [])] + [None] * 12
        tm = _np(tm_matrix(get(p, "transform")))
        pos2d = f.createIfcAxis2Placement2D(
            f.createIfcCartesianPoint((float(tm[0, 3]), float(tm[1, 3]))),
            f.createIfcDirection((float(tm[0, 0]), float(tm[1, 0]))))
        mirrored = np.linalg.det(tm[:2, :2]) < 0
        if ordinal == PROFILE_CIRCLE:
            return f.createIfcCircleProfileDef("AREA", None, pos2d, prm[0]), prm[0]
        if ordinal == PROFILE_RECTANGLE and not mirrored:
            return f.createIfcRectangleProfileDef("AREA", None, pos2d, prm[0], prm[1]), None
        if ordinal == PROFILE_RECTANGLE:
            x, y = prm[0] / 2, prm[1] / 2
            pts = [(-x, -y), (x, -y), (x, y), (-x, y)]
        elif ordinal == PROFILE_L:
            Y, X, lx, ly = prm[0], prm[1], prm[2], prm[3]
            variant = L_VARIANT
            x0, y0 = -X / 2, -Y / 2
            pts = [(x0, y0), (x0 + X, y0), (x0 + X, y0 + ly), (x0 + lx, y0 + ly),
                   (x0 + lx, y0 + Y), (x0, y0 + Y)]
        elif ordinal == PROFILE_STEPPED:
            Y, X, T, a, b, o = prm[0], prm[1], prm[2], prm[3], prm[4], prm[9] or 0.0
            variant = STEPPED_VARIANT
            if variant[2]:
                a, b = b, a
            x0, y0 = -X / 2, -Y / 2
            xl = (X - T) / 2 + o
            pts = [(x0, y0), (x0 + X, y0), (x0 + X, y0 + b), (x0 + xl + T, y0 + b),
                   (x0 + xl + T, y0 + Y), (x0 + xl, y0 + Y), (x0 + xl, y0 + a), (x0, y0 + a)]
        else:
            self.warn(f"pprof:{ordinal}",
                      f"parametric profile type {ordinal} unknown - written as bounding rectangle")
            x, y = (prm[0] or 1.0) / 2, (prm[1] or prm[0] or 1.0) / 2
            pts = [(-x, -y), (x, -y), (x, y), (-x, y)]
        if ordinal in (PROFILE_L, PROFILE_STEPPED):
            mx, my = (-1 if variant[0] else 1), (-1 if variant[1] else 1)
            pts = [(px * mx, py * my) for px, py in pts]
        pts = [tuple(float(v) for v in (tm @ np.array([px, py, 0.0, 1.0]))[:2]) for px, py in pts]
        return self.polygon_profile(pts, []), None

    def polyline2d(self, pts):
        pts = [tuple(float(v) for v in p) for p in pts]
        if len(pts) > 1 and np.allclose(pts[0], pts[-1]):
            pts = pts[:-1]
        pts = pts + [pts[0]]
        return self.f.createIfcPolyline([self.f.createIfcCartesianPoint(p) for p in pts])

    def polygon_profile(self, outer, inners):
        if inners:
            return self.f.createIfcArbitraryProfileDefWithVoids(
                "AREA", None, self.polyline2d(outer), [self.polyline2d(i) for i in inners])
        return self.f.createIfcArbitraryClosedProfileDef("AREA", None, self.polyline2d(outer))

    def extrusion(self, g, t):
        f = self.f
        prof = prop_value(get(g, "profile"))
        route = [_point(q) for q in jlist(prop_value(get(g, "route")))]
        if prof is None or len(route) < 2:
            return None, None
        area, radius = self.profile(prof)
        if area is None:
            return None, None
        if radius is not None:  # rebar etc.: circle swept along the route
            pts = []
            for q in route:
                q = _apply(t, q)
                if not pts or np.linalg.norm(q - pts[-1]) > 1e-6:
                    pts.append(q)
            if len(pts) < 2:
                return None, None
            directrix = f.createIfcPolyline(
                [f.createIfcCartesianPoint(tuple(float(v) for v in q)) for q in pts])
            solid = f.createIfcSweptDiskSolid(directrix, float(radius), None, 0.0, float(len(pts) - 1))
            return solid, "AdvancedSweptSolid" if self.schema != "IFC2X3" else "SolidModel"
        if len(route) > 2:
            self.warn("route", "multi-segment extrusion of a non-circular profile: only the first segment is used")
        p0, p1 = route[0], route[1]
        d = p1 - p0
        depth = float(np.linalg.norm(d))
        if depth < 1e-9:
            return None, None
        pos = t @ _translate(p0)
        direction = _unit(np.linalg.inv(_orthonormal(pos))[:3, :3] @ _rotate(t, d))
        solid = f.createIfcExtrudedAreaSolid(
            area, self.axis3d(pos), f.createIfcDirection(tuple(float(v) for v in direction)), depth)
        return solid, "SweptSolid"

    def halfspace(self, g, t):
        """Solibri half space = the region on the side the normal points to."""
        f = self.f
        pt = _apply(t, _point(get(g, "pt")))
        n = _unit(_rotate(t, _point(get(g, "normal"))))
        ref = _perpendicular(n)
        place = f.createIfcAxis2Placement3D(
            f.createIfcCartesianPoint(tuple(float(v) for v in pt)),
            f.createIfcDirection(tuple(float(v) for v in n)),
            f.createIfcDirection(tuple(float(v) for v in ref)))
        plane = f.createIfcPlane(place)
        poly = jlist(get(g, "boundingPolyline"))
        if short_cls(g) == "BoundedHalfspace" and len(poly) >= 3:
            y = np.cross(n, ref)
            pts2d = []
            for q in poly:
                v = _apply(t, _point(q)) - pt
                pts2d.append((float(v @ ref), float(v @ y)))
            return f.createIfcPolygonalBoundedHalfSpace(plane, False, place, self.polyline2d(pts2d))
        return f.createIfcHalfSpaceSolid(plane, False)

    def csg(self, g, t_el_inv, t):
        op = short_cls(get(g, "operation"))
        a, _ = self.emit(get(g, "child1"), t_el_inv, t)
        t2 = t @ _np(tm_matrix(get(g, "child2Transformation")))
        b, _ = self.emit(get(g, "child2"), t_el_inv, t2)
        if a is None:
            return None, None
        if b is None:
            return a, "SweptSolid"
        operator = {"Difference": "DIFFERENCE", "Union": "UNION", "Intersection": "INTERSECTION"}.get(op)
        if operator is None:
            self.warn("csgop:" + op, f"CSG operation {op} not supported - operand kept")
            return a, "SweptSolid"
        clip_ok = (operator == "DIFFERENCE" and b.is_a("IfcHalfSpaceSolid")
                   and (a.is_a("IfcSweptAreaSolid") or a.is_a("IfcBooleanClippingResult")))
        cls_name = "IfcBooleanClippingResult" if clip_ok else "IfcBooleanResult"
        return self.f.create_entity(cls_name, operator, a, b), "Clipping" if clip_ok else "CSG"

    def brep(self, g, t):
        f = self.f
        verts = [num(v) for v in (get(g, "vertices") or [])]
        contours = [int(num(c)) for c in (get(g, "contours") or [])]
        strips = [int(num(s)) for s in (get(g, "strips") or [])]
        pts = [_apply(t, np.array(verts[i:i + 3])) for i in range(0, len(verts) - 2, 3)]
        cache = {}

        def cp(p):
            k = tuple(round(float(v), 6) for v in p)
            if k not in cache:
                cache[k] = f.createIfcCartesianPoint(k)
            return cache[k]

        faces, vi, si = [], 0, 0
        for nloops in contours:
            bounds = []
            for li in range(nloops):
                n = strips[si]
                si += 1
                loop = f.createIfcPolyLoop([cp(p) for p in pts[vi:vi + n]])
                vi += n
                bounds.append(f.createIfcFaceOuterBound(loop, True) if li == 0
                              else f.createIfcFaceBound(loop, True))
            faces.append(f.createIfcFace(bounds))
        if not faces:
            return None, None
        return f.createIfcFacetedBrep(f.createIfcClosedShell(faces)), "Brep"

    def style(self, item, material_info):
        if material_info is None or item is None:
            return
        f = self.f
        rgb = tuple(round(float(num(get(material_info, k)) or 0.0), 4) for k in ("red", "green", "blue"))
        transparency = round(float(num(get(material_info, "transparency")) or 0.0), 4)
        key = rgb + (transparency,)
        st = self.styles.get(key)
        if st is None:
            colour = f.createIfcColourRgb(None, *rgb)
            rendering = f.createIfcSurfaceStyleRendering(colour, transparency, None, None, None, None,
                                                         None, None, "FLAT")
            st = f.createIfcSurfaceStyle(None, "BOTH", [rendering])
            if self.schema == "IFC2X3":
                st = f.createIfcPresentationStyleAssignment([st])
            self.styles[key] = st
        f.createIfcStyledItem(item, [st], None)

    def shape(self, el, placement_world):
        geoms = self.doc.related("geometry", el) or jlist(get(el, "children"))
        if not geoms:
            return None
        t_el_inv = np.linalg.inv(_orthonormal(placement_world))
        items, kinds = [], set()
        for g in geoms:
            if not short_cls(g):
                continue
            try:
                item, kind = self.emit(g, t_el_inv, IDENTITY)
            except Exception as exc:  # noqa: BLE001 - keep going, report once per type
                self.warn("err:" + short_cls(g), f"geometry {short_cls(g)} failed: {exc}")
                continue
            if item is None:
                continue
            mat = prop_value(get(g, "material")) or get(g, "importedMaterialInfo")
            self.style(item, mat)
            items.append(item)
            kinds.add(kind)
        if not items:
            return None
        rep_type = kinds.pop() if len(kinds) == 1 else "SolidModel"
        rep = self.f.createIfcShapeRepresentation(self.body, "Body", rep_type, items)
        return self.f.createIfcProductDefinitionShape(None, None, [rep])

    # ------------------------------------------------------------ properties
    def value(self, p, raw):
        f = self.f
        vtype = jstr(get(p, "importedValueType"))
        if isinstance(raw, bool):
            return f.create_entity("IfcBoolean", raw)
        if vtype:
            name = self.entity_name(vtype)
            if name and not vtype.upper().endswith("ENUM"):
                try:
                    if isinstance(raw, (int, float)):
                        if "POSITIVE" in vtype.upper() and raw <= 0:
                            raise ValueError
                        return f.create_entity(name, float(raw) if "COUNT" not in vtype.upper() else int(raw))
                    return f.create_entity(name, str(raw))
                except Exception:  # noqa: BLE001
                    pass
        if isinstance(raw, int) and not isinstance(raw, bool):
            return f.create_entity("IfcInteger", raw)
        if isinstance(raw, float):
            return f.create_entity("IfcReal", raw)
        return f.create_entity("IfcLabel", str(raw))

    def psets(self, obj, product):
        for pset_name, props in property_sets(obj).items():
            if not pset_name or pset_name in SKIP_PSETS:
                continue
            if pset_name in QUANTITY_PSETS:
                self.quantities(pset_name, props, product)
                continue
            out = []
            for p in props:
                raw = prop_value(p)
                if raw is None or short_cls(p) == "PropertySet":
                    continue
                if not isinstance(raw, (str, int, float, bool)):
                    raw = str(raw)
                out.append(self.f.createIfcPropertySingleValue(
                    jstr(get(p, "name")) or "?", None, self.value(p, raw), None))
            if out:
                ps = self.root("IfcPropertySet", Name=pset_name, HasProperties=out)
                self.root("IfcRelDefinesByProperties", RelatedObjects=[product],
                          RelatingPropertyDefinition=ps)

    def quantities(self, name, props, product):
        qs = []
        for p in props:
            raw = prop_value(p)
            vtype = (jstr(get(p, "importedValueType")) or "").upper()
            spec = QUANTITY_TYPES.get(vtype)
            if raw is None or spec is None or not isinstance(raw, (int, float)):
                continue
            qcls, attr = spec
            qs.append(self.f.create_entity(qcls, Name=jstr(get(p, "name")) or "?",
                                           **{attr: int(raw) if attr == "CountValue" else float(raw)}))
        if qs:
            eq = self.root("IfcElementQuantity", Name=name, Quantities=qs)
            self.root("IfcRelDefinesByProperties", RelatedObjects=[product],
                      RelatingPropertyDefinition=eq)

    def material(self, el, product):
        mats = [m for m in jlist(prop_value(get(el, "material"))) if short_cls(m) == "SMaterial"]
        names = tuple(jstr(prop_value(get(m, "name"))) or "Material" for m in mats)
        if not names:
            return
        if names not in self.materials:
            ms = [self.f.createIfcMaterial(n) for n in names]
            self.materials[names] = ms[0] if len(ms) == 1 else self.f.createIfcMaterialList(ms)
        self.material_rels.setdefault(names, []).append(product)

    def type_object(self, el, product, ifc_class):
        t = prop_value(get(el, "type"))
        if t is None:
            return
        type_class = self.entity_name(ifc_class + "Type")
        if type_class is None:
            return
        key = (id(t), type_class)
        if key not in self.types:
            name = jstr(prop_value(get(t, "code")))
            obj = self.root(type_class, Name=name, Description=jstr(prop_value(get(t, "description"))))
            if hasattr(obj, "PredefinedType"):
                try:
                    obj.PredefinedType = "NOTDEFINED"
                except Exception:  # noqa: BLE001
                    pass
            self.types[key] = obj
        self.type_rels.setdefault(key, []).append(product)

    # -------------------------------------------------------------- products
    def product(self, obj, default_class, relative_to=None):
        ifc_class = self.entity_name(jstr(get(obj, "ifcType")) or default_class) or default_class
        if self.s.declaration_by_name(ifc_class).is_abstract():
            ifc_class = default_class
        world = self.world(get(obj, "coordinateSystem"))
        attrs = dict(
            Name=jstr(prop_value(get(obj, "label"))),
            Description=jstr(prop_value(get(obj, "description"))),
            ObjectType=jstr(prop_value(get(obj, "objectType"))),
        )
        try:
            prod = self.root(ifc_class, get(obj, "uniqueId"), **attrs)
        except Exception:  # noqa: BLE001
            self.warn("cls:" + ifc_class, f"{ifc_class} not valid in {self.schema} - using proxy")
            ifc_class = "IfcBuildingElementProxy"
            prod = self.root(ifc_class, get(obj, "uniqueId"), **attrs)
        if hasattr(prod, "ObjectPlacement"):
            prod.ObjectPlacement = self.local_placement(_orthonormal(world))
        tag = jstr(get(obj, "bimToolId"))
        if tag and hasattr(prod, "Tag"):
            prod.Tag = tag
        pre = jstr(prop_value(get(obj, "predefinedType")))
        if hasattr(prod, "PredefinedType"):
            try:
                prod.PredefinedType = pre if pre else None
            except Exception:  # noqa: BLE001
                prod.PredefinedType = None
            if prod.PredefinedType is None and self._mandatory(ifc_class, "PredefinedType"):
                prod.PredefinedType = "NOTDEFINED"
        if hasattr(prod, "LongName"):
            prod.LongName = jstr(prop_value(get(obj, "longName")))
        if ifc_class == "IfcReinforcingBar":
            self.rebar_attributes(obj, prod)
        if ifc_class == "IfcBuildingStorey":
            elev = num(prop_value(get(obj, "elevation")))
            prod.Elevation = float(world[2, 3]) if elev is None else elev
        if hasattr(prod, "CompositionType"):
            ct = jstr(prop_value(get(obj, "compositionType")))
            try:
                prod.CompositionType = ct or "ELEMENT"
            except Exception:  # noqa: BLE001
                prod.CompositionType = "ELEMENT"
        if prod.is_a("IfcProduct"):
            shape = self.shape(obj, world)
            if shape is not None:
                prod.Representation = shape
        self.psets(obj, prod)
        self.material(obj, prod)
        self.type_object(obj, prod, ifc_class)
        return prod

    def _mandatory(self, ifc_class, attr):
        decl = self.s.declaration_by_name(ifc_class)
        for a in decl.all_attributes():
            if a.name() == attr:
                return not a.optional()
        return False

    def rebar_attributes(self, obj, prod):
        dims = {jstr(get(p, "name")): prop_value(p) for p in property_sets(obj).get("Ifc Dimensions", [])}
        for attr in ("NominalDiameter", "CrossSectionArea", "BarLength"):
            v = dims.get(attr)
            if isinstance(v, (int, float)) and v > 0:
                setattr(prod, attr, float(v))
        role = jstr(dims.get("BarRole"))
        if self.schema == "IFC2X3":
            prod.SteelGrade = jstr(dims.get("SteelGrade")) or ""
            try:
                prod.BarRole = role or "NOTDEFINED"
            except Exception:  # noqa: BLE001
                prod.BarRole = "USERDEFINED"
            for attr in ("NominalDiameter", "CrossSectionArea", "BarLength"):
                if getattr(prod, attr) is None:
                    setattr(prod, attr, 1.0)
        elif role and hasattr(prod, "PredefinedType"):
            try:
                prod.PredefinedType = role
            except Exception:  # noqa: BLE001
                pass

    def aggregate(self, whole, parts):
        if parts:
            self.root("IfcRelAggregates", RelatingObject=whole, RelatedObjects=parts)

    def contain(self, structure, elements):
        if elements:
            self.root("IfcRelContainedInSpatialStructure", RelatingStructure=structure,
                      RelatedElements=elements)

    # ------------------------------------------------------------------ run
    def _count(self, obj, seen):
        if id(obj) in seen:
            return 0
        seen.add(id(obj))
        return 1 + sum(self._count(p, seen) for p in self.doc.related("decomposes", obj))

    def _projects_by_model(self):
        """{id(SModel): [SProject]} - a project belongs to the submodel at the root of
        its sites' coordinate chain."""
        doc = self.doc
        model_cs = {id(get(sm, "coordinateSystem")): sm for sm in doc.smodels
                    if get(sm, "coordinateSystem") is not None}
        out = {}
        for proj in doc.owners_of("contains"):
            if jstr(get(proj, "ifcType")) != "IfcProject":
                continue
            owner = None
            for site in doc.related("contains", proj):
                node = get(site, "coordinateSystem")
                for _ in range(64):
                    if node is None or owner is not None:
                        break
                    owner = model_cs.get(id(node))
                    node = prop_value(get(node, "origin"))
            if owner is not None:
                out.setdefault(id(owner), []).append(proj)
        return out

    def export(self, models, out_path, project_name="Merged SMC"):
        if not models:
            raise ExportError("No models selected")
        self.doc = models[0].doc
        if self.doc is None:
            raise ExportError("These models do not come from a Solibri object-stream SMC")
        self.project = self.root("IfcProject", Name=project_name, UnitsInContext=self.units,
                                 RepresentationContexts=[self.context])

        for m in models:  # positions as shown/edited in the GUI (metres -> mm)
            cs = get(m.smodel, "coordinateSystem")
            if cs is not None:
                mm = np.array(m.matrix, dtype=float)
                mm[:3, 3] *= M_TO_MM
                self.model_override[id(cs)] = mm

        by_model = self._projects_by_model()
        plan, seen = [], set()
        for m in models:
            projects = by_model.get(id(m.smodel), [])
            if not projects:
                self.log(f"  ! no project found for model {m.name}")
            for proj in projects:
                n = 0
                for site in self.doc.related("contains", proj):
                    for b in self.doc.related("contains", site):
                        for st in self.doc.related("contains", b):
                            for e in self.doc.related("contains", st):
                                n += self._count(e, seen)
                plan.append((m, proj, n))
        self._total = max(sum(p[2] for p in plan), 1)
        self._done = 0
        self.log(f"{self._total} elements to export")

        for m, proj, _n in plan:
            self.log(f"Model {m.short_name or ''}: {m.name}")
            site_objs = []
            for site in self.doc.related("contains", proj):
                s_ifc = self.product(site, "IfcSite")
                site_objs.append(s_ifc)
                self.model_info(m, proj, s_ifc)
                b_objs = []
                for b in self.doc.related("contains", site):
                    b_ifc = self.product(b, "IfcBuilding")
                    b_objs.append(b_ifc)
                    st_objs = []
                    for st in self.doc.related("contains", b):
                        st_ifc = self.product(st, "IfcBuildingStorey")
                        st_objs.append(st_ifc)
                        seen = set()
                        contained = [self._element(e, seen) for e in self.doc.related("contains", st)]
                        self.contain(st_ifc, [c for c in contained if c is not None])
                    self.aggregate(b_ifc, st_objs)
                self.aggregate(s_ifc, b_objs)
            self.aggregate(self.project, site_objs)

        for key, objs in self.material_rels.items():
            self.root("IfcRelAssociatesMaterial", RelatedObjects=objs,
                      RelatingMaterial=self.materials[key])
        for key, objs in self.type_rels.items():
            self.root("IfcRelDefinesByType", RelatedObjects=objs, RelatingType=self.types[key])

        self.log(f"Writing {out_path} ...")
        if self.progress:
            self.progress(0.99)
        self.f.write(out_path)
        if self.progress:
            self.progress(1.0)
        for key, n in self.warnings.items():
            if n > 1:
                self.log(f"  ({key}: {n} times)")
        self.log("Done.")

    def model_info(self, m, proj, site):
        """The source model's identity and file header (stored on its SProject in the
        SMC) as property sets on the model's site, since the projects are merged."""
        info = [("Name", m.name), ("Code", m.short_name), ("Category", ", ".join(m.categories)),
                ("OriginalFile", m.original_path), ("ProjectName", jstr(prop_value(get(proj, "label")))),
                ("ProjectGlobalId", jstr(get(proj, "uniqueId")))]
        props = [self.f.createIfcPropertySingleValue(k, None, self.f.create_entity("IfcLabel", str(v)), None)
                 for k, v in info if v]
        ps = self.root("IfcPropertySet", Name="SMC Model", HasProperties=props)
        self.root("IfcRelDefinesByProperties", RelatedObjects=[site], RelatingPropertyDefinition=ps)
        self.psets(proj, site)

    def _element(self, obj, seen):
        """Write an element and its decomposition; returns the IFC element."""
        if id(obj) in seen:
            return None
        seen.add(id(obj))
        prod = self.product(obj, "IfcBuildingElementProxy")
        self._done += 1
        if self.progress and self._done % 25 == 0:
            self.progress(min(0.98 * self._done / self._total, 0.98))
        parts = [self._element(p, seen) for p in self.doc.related("decomposes", obj)]
        self.aggregate(prod, [p for p in parts if p is not None])
        return prod


def export_models(models, out_path, schema="IFC4", log=print, progress=None, project_name=None):
    """Export SMC submodels (from smc_java.read_java_smc) to one IFC file."""
    ex = Exporter(schema=schema, log=log, progress=progress)
    ex.export(models, out_path, project_name=project_name or "Merged SMC")
    return ex
