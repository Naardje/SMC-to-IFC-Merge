# SMC to IFC Merge

A small desktop tool that opens a Solibri `.smc` file, shows its submodels in a
tree (grouped by category), lets you tick the ones you want and exports them as
**one merged IFC**. Each model's position in Solibri (moved / rotated) is applied
in the IFC.

The SMC contains the complete models, so **no separate IFC files are needed**:
the IFC is rebuilt from the data stored in the SMC.

## Download

**[⬇ Download the latest version (ZIP)](https://github.com/Naardje/SMC-to-IFC-Merge/archive/refs/heads/main.zip)**

Unzip it, then double-click **`start.bat`** (Windows). On first run it creates a
private Python environment in a `.venv` folder next to the program and installs the
required packages there (one-time download). Later starts reuse that folder, so
nothing is downloaded again. Delete `.venv` to force a clean reinstall.
Python 3.10+ must be installed ([python.org](https://www.python.org/downloads/),
tick *Add python.exe to PATH* during setup).

## Install (manual)

```bash
pip install -r requirements.txt
```

## Run

```bash
python app.py
```

1. **Browse...** to pick an `.smc` file. A progress bar shows the loading; the
   models then appear in a tree, grouped by their Solibri **category**, with the
   Solibri model code (A, B, C, ...) in the *Code* column.
2. Click a model or category to tick it. Ticking a category ticks every model in it.
3. Check the **Position** columns (mm / degrees): this is where the model sits in
   Solibri. Double-click a model to override its position.
4. Choose the **IFC schema** (IFC4 or IFC2X3) and click **Export merged IFC...**.
   A progress bar shows the export.

## What is exported

From the SMC data, per selected model:

- spatial structure: project → site → building → storey → space (and any other
  spatial element), with the original GlobalIds;
- every element (walls, slabs, beams, columns, windows, doors, precast parts,
  assemblies, reinforcing bars, furniture, MEP parts, proxies, ...) with its IFC
  class, name, tag, object type, predefined type and decomposition;
- openings, with the element they cut (`IfcRelVoidsElement`) and the window or
  door that fills them (`IfcRelFillsElement`);
- property sets, base quantities, materials and colours;
- the original type objects (`IfcWallType`, `IfcWindowType`/`IfcWindowStyle`, ...)
  with their GlobalIds and property sets;
- geometry: extrusions (rectangle, circle, I, L, angle, trapezium, rectangular and
  circular hollow, stepped and free-form profiles), bars swept along their bending
  shape, mapped (repeated) geometry, multi-part geometry, cut-outs (half-space
  clippings) and boundary representations.

All selected models are placed under one `IfcProject` named after the SMC file.
Each model's site gets a property set **SMC Model** (name, code, category, original
IFC file) plus the original file's header data, so you can see where every part
comes from.

## How it works

- `smc_java.py` reads the SMC. Solibri Office stores the project as a ZIP holding a
  Java object stream; the tool decodes that stream (with `javaobj-py3`) and reads
  the stored objects: submodels (`shortName`, category, the source IFC's name and
  the model's coordinate system, i.e. the placement set in Solibri), and every
  object's attributes, relations, properties and geometry.
- `smc_export.py` writes those objects as IFC with IfcOpenShell. Positions follow the
  chain of coordinate systems of each object, which ends at the model's coordinate
  system, so a model moved in Solibri ends up at the same place in the IFC.
- `smc_reader.py` holds the model list, the *Inspect SMC* report and a fallback for
  SMC files that embed the IFC files themselves (`ifc_merge.py` then merges those).

## Limitations

- **The SMC format is not publicly documented.** The reader was built from
  Solibri Office SMC samples. If another Solibri version gives no models, missing
  elements or wrong geometry, click **Inspect SMC** and share the report.
- The geometry is rebuilt from Solibri's own representation. It matches the
  model shape, but is not always written with the same IFC entities as the
  original IFC (e.g. a profile may become a polyline profile).
- Geometry types that did not occur in the samples are written from Solibri's
  stored triangle mesh when there is one, otherwise skipped; both are reported in
  the log.
- Rotation editing in the GUI is about the Z axis only. Full 3D placements read
  from the SMC are applied as-is.
- A model with more than one category is listed under its first category.

## Tests

```bash
pip install pytest
python -m pytest tests
```

## License and third-party software

This tool is released under the [MIT License](LICENSE).

It contains no Solibri software, code or files. It only reads the data in SMC
files that you open with it, for interoperability with IFC. Solibri is a trademark
of its owner; this project is not affiliated with or endorsed by Solibri.

The test fixture in `tests/fixture_src/` is a tiny SMC-like file generated by our
own Java code, which reproduces the class and field *names* found in an SMC stream
so the reader can be tested. It contains no Solibri code or data.

Dependencies (installed separately, under their own licenses):
[IfcOpenShell](https://ifcopenshell.org) (LGPL-3.0-or-later) and
[javaobj-py3](https://github.com/tcalmant/python-javaobj) (Apache-2.0).
