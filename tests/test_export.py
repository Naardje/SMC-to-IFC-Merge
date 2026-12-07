"""SMC -> IFC export from the SMC data itself (tests/fixture.smc)."""
import math
import os
import sys

import numpy as np
import pytest
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from smc_export import export_models  # noqa: E402
from smc_reader import read_smc  # noqa: E402

FIXTURE = os.path.join(HERE, "fixture.smc")


def volume(el):
    st = ifcopenshell.geom.settings()
    sh = ifcopenshell.geom.create_shape(st, el)
    v = np.array(sh.geometry.verts).reshape(-1, 3)
    fc = np.array(sh.geometry.faces).reshape(-1, 3)
    a, b, c = v[fc[:, 0]], v[fc[:, 1]], v[fc[:, 2]]
    return abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6) * 1e9  # m3 -> mm3


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
def test_export_fixture(tmp_path, schema):
    models = [m for m in read_smc(FIXTURE) if m.short_name in ("A", "B")]
    out = tmp_path / "out.ifc"
    ticks = []
    export_models(models, str(out), schema=schema, log=lambda *_: None, progress=ticks.append,
                  project_name="fixture")
    assert ticks and ticks[-1] == 1.0
    f = ifcopenshell.open(str(out))
    assert f.schema == schema
    assert len(f.by_type("IfcProject")) == 1
    assert len(f.by_type("IfcSite")) == 2
    plates = {p.GlobalId[:2]: p for p in f.by_type("IfcBuildingElementPart")}
    assert set(plates) == {"AA", "BB"}
    assert plates["AA"].GlobalId == "AAPLATE000000000000000"  # original GlobalId kept
    assert plates["AA"].Name == "Plate" and plates["AA"].Tag == "N1"

    # positions include the model placement set in Solibri (mm)
    pa = ifcopenshell.util.placement.get_local_placement(plates["AA"].ObjectPlacement)
    pb = ifcopenshell.util.placement.get_local_placement(plates["BB"].ObjectPlacement)
    assert np.allclose(pa[:3, 3], [503000, 400000, 0])
    assert np.allclose(pb[:3, 3], [100, 3000, -200])  # rotated 90 degrees + moved
    assert np.allclose(pb[:3, 0], [0, 1, 0])

    # plate 2000 x 1000 x 60 minus a 10 x 10 chamfer along its 2000 mm edge
    assert volume(plates["AA"]) == pytest.approx(2000 * 1000 * 60 - 2000 * 10 * 10 / 2, rel=1e-4)

    bars = f.by_type("IfcReinforcingBar")
    assert len(bars) == 2
    assert volume(bars[0]) == pytest.approx(math.pi * 5 ** 2 * 1800, rel=0.02)
    # bar is part of the plate
    assert {ue.get_aggregate(b).GlobalId[:2] for b in bars} == {"AA", "BB"}

    q = ue.get_psets(plates["AA"], qtos_only=True)["BaseQuantities"]
    assert q["NetArea"] == pytest.approx(2.0)
    # plate is in the storey
    assert ue.get_container(plates["AA"]).is_a("IfcBuildingStorey")


def test_model_info_on_site(tmp_path):
    models = [m for m in read_smc(FIXTURE) if m.short_name == "A"]
    out = tmp_path / "out.ifc"
    export_models(models, str(out), log=lambda *_: None)
    f = ifcopenshell.open(str(out))
    site = f.by_type("IfcSite")[0]
    info = ue.get_psets(site)["SMC Model"]
    assert info["Code"] == "A" and info["Category"] == "Cat2" and info["Name"] == "Arch"


def world_bbox(el, openings=True):
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    st.set("disable-opening-subtractions", not openings)
    v = np.array(ifcopenshell.geom.create_shape(st, el).geometry.verts).reshape(-1, 3) * 1000
    return v.min(axis=0), v.max(axis=0)


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
def test_openings_types_spaces(tmp_path, schema):
    models = [m for m in read_smc(FIXTURE) if m.short_name == "A"]
    out = tmp_path / "out.ifc"
    export_models(models, str(out), schema=schema, log=lambda *_: None)
    f = ifcopenshell.open(str(out))
    wall = f.by_guid("AAWALL0000000000000000")
    opening = f.by_guid("AAOPENING0000000000000")
    window = f.by_guid("AAWINDOW00000000000000")

    # geometry placed by its own matrix: wall at x = 10000..14000 (+ model move 500000, 400000)
    lo, hi = world_bbox(wall, openings=False)
    assert np.allclose(lo, [510000, 400000, 0], atol=1e-3)
    assert np.allclose(hi, [514000, 400200, 3000], atol=1e-3)
    lo, hi = world_bbox(opening)
    assert np.allclose(lo, [511000, 400000, 0], atol=1e-3)
    assert np.allclose(hi, [512000, 400200, 2000], atol=1e-3)

    # opening cuts the wall and is filled by the window
    assert [r.RelatedOpeningElement for r in wall.HasOpenings] == [opening]
    assert [r.RelatedBuildingElement for r in opening.HasFillings] == [window]
    assert volume(wall) == pytest.approx(4000 * 200 * 3000 - 1000 * 2000 * 200, rel=1e-4)

    # the original type object, with its GlobalId and property set
    wtype = ue.get_type(wall)
    assert wtype.is_a("IfcWallType") and wtype.GlobalId == "AAWALLTYPE000000000000"
    assert wtype.Name == "WT1"
    assert ue.get_psets(wtype)["Pset_WallCommon"]["Reference"] == "WT-ref"

    # space aggregated under the storey, wall and window contained in it
    space = f.by_guid("AASPACE000000000000000")
    storey = ue.get_aggregate(space)
    assert storey.is_a("IfcBuildingStorey")
    assert ue.get_container(wall) == storey and ue.get_container(window) == storey
