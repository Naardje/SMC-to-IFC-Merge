"""Java-stream SMC reader + merge, using tests/fixture.smc (see fixture_src/)."""
import os
import shutil
import sys

import ifcopenshell
import ifcopenshell.util.placement

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from ifc_merge import merge  # noqa: E402
from smc_reader import read_smc, relocate_ifcs, xyz_rz_from_matrix  # noqa: E402
from test_merge import make_ifc  # noqa: E402

FIXTURE = os.path.join(HERE, "fixture.smc")


def test_read_java_smc():
    models = read_smc(FIXTURE)
    by = {m.short_name: m for m in models}
    assert set(by) == {"A", "B", "C"}
    assert [m.short_name for m in models] == ["B", "A", "C"]  # sorted by category
    assert by["A"].group == ["Cat2"] and by["B"].group == ["Cat1"]
    assert by["A"].name == "Arch" and by["A"].schema == "IFC4"
    assert by["A"].original_path == "C:\\Projects\\demo\\Arch.ifc"
    x, y, z, rz = xyz_rz_from_matrix(by["A"].matrix)  # mm in SMC -> m internally
    assert (round(x, 6), round(y, 6), round(rz, 6)) == (500, 400, 0)
    x, y, z, rz = xyz_rz_from_matrix(by["B"].matrix)
    assert (round(x, 6), round(z, 6), round(rz, 6)) == (0.1, -0.2, 90)
    assert xyz_rz_from_matrix(by["C"].matrix) == (0, 0, 0, 0)
    assert by["C"].transform_source == "Solibri (not moved)"


def test_merge_java_smc(tmp_path):
    ifc_dir = tmp_path / "ifcs"
    ifc_dir.mkdir()
    for n in ("Arch", "Constr", "Mep"):
        make_ifc(str(ifc_dir / f"{n}.ifc"), f"Wall{n}")
    smc = tmp_path / "project.smc"
    shutil.copy(FIXTURE, smc)
    models = read_smc(str(smc))
    assert not any(m.external_path for m in models)
    assert relocate_ifcs(models, str(ifc_dir)) == 3
    out = tmp_path / "merged.ifc"
    merge(models, str(smc), str(out), log=lambda *_: None)
    f = ifcopenshell.open(str(out))
    pos = {w.Name: ifcopenshell.util.placement.get_local_placement(w.ObjectPlacement)
           for w in f.by_type("IfcWall")}
    assert [round(v) for v in pos["WallArch"][:3, 3]] == [500000, 400000, 0]
    assert [round(v) for v in pos["WallConstr"][:3, 3]] == [100, 0, -200]
    assert round(pos["WallConstr"][1][0], 6) == 1.0  # rotated +90 degrees about Z
    assert [round(v) for v in pos["WallMep"][:3, 3]] == [0, 0, 0]
