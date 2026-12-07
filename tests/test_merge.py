"""End-to-end test with a synthetic SMC (ZIP with IFCs + XML metadata)."""
import os
import sys
import zipfile

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.project
import ifcopenshell.util.placement

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ifc_merge import merge  # noqa: E402
from smc_reader import read_smc, xyz_rz_from_matrix  # noqa: E402


def make_ifc(path, wall_name, mm=True):
    f = ifcopenshell.api.project.create_file(version="IFC4")
    proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="P")
    ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "MILLIMETERS" if mm else "METERS"})
    ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
    site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
    ifcopenshell.api.run("aggregate.assign_object", f, relating_object=proj, products=[site])
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=site)
    wall = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcWall", name=wall_name)
    ifcopenshell.api.run("spatial.assign_container", f, relating_structure=site, products=[wall])
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=wall)
    wall.ObjectPlacement.PlacementRelTo = site.ObjectPlacement
    f.write(path)


def test_end_to_end(tmp_path):
    a, b = tmp_path / "Arch.ifc", tmp_path / "Constr.ifc"
    make_ifc(str(a), "WallA")
    make_ifc(str(b), "WallB")
    smc = tmp_path / "project.smc"
    xml = """<?xml version="1.0"?>
<project>
  <model name="Architect"><file>Arch.ifc</file>
    <transformation x="10" y="20" z="0"/><rotation angle="90deg"/></model>
  <model name="Structure"><file>Constr.ifc</file></model>
</project>"""
    with zipfile.ZipFile(smc, "w") as z:
        z.write(a, "models/Arch.ifc")
        z.write(b, "models/Constr.ifc")
        z.writestr("project.xml", xml)

    models = read_smc(str(smc))
    by = {m.name: m for m in models}
    assert set(by) == {"Architect", "Structure"}
    x, y, z_, rz = xyz_rz_from_matrix(by["Architect"].matrix)
    assert (round(x), round(y), round(rz)) == (10, 20, 90)

    out = tmp_path / "merged.ifc"
    merge(models, str(smc), str(out), log=lambda *_: None)
    f = ifcopenshell.open(str(out))
    assert len(f.by_type("IfcProject")) == 1
    walls = {w.Name: w for w in f.by_type("IfcWall")}
    assert set(walls) == {"WallA", "WallB"}
    ma = ifcopenshell.util.placement.get_local_placement(walls["WallA"].ObjectPlacement)
    mb = ifcopenshell.util.placement.get_local_placement(walls["WallB"].ObjectPlacement)
    assert round(ma[0][3]) == 10000 and round(ma[1][3]) == 20000  # mm
    assert round(ma[1][0], 6) == 1.0  # rotated 90 degrees
    assert round(mb[0][3]) == 0
    sites = f.by_type("IfcSite")
    proj = f.by_type("IfcProject")[0]
    assert all(s.Decomposes[0].RelatingObject == proj for s in sites)
