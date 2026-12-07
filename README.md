# SMC to IFC Merge

A small desktop tool that opens a Solibri `.smc` file, shows its submodels in a
tree, lets you tick the ones you want and exports them as **one merged IFC**.
Each model's position in Solibri is applied as its new position in the IFC.

## Download

**[⬇ Download the latest version (ZIP)](https://github.com/Naardje/SMC-to-IFC-Merge/archive/refs/heads/main.zip)**

Unzip it, then double-click **`start.bat`** (Windows). On first run it installs the
required Python packages; after that it just opens the app.
Python 3.10+ must be installed ([python.org](https://www.python.org/downloads/),
tick *Add python.exe to PATH* during setup).

## Install (manual)

Needs Python 3.10+ (tkinter is included with the standard Windows/macOS installers).

```bash
pip install -r requirements.txt
```

## Run

```bash
python app.py
```

1. **Browse...** to pick an `.smc` file. The models appear in a tree, grouped by
   their Solibri **category** (with the Solibri model code A, B, C, ... in the *Code* column).
   Large SMC files take a few seconds to load.
2. The SMC does not contain the IFC files themselves, only their paths. If the IFCs
   are not at the stored path (e.g. on another PC), click **IFC folder...** and
   choose the folder that holds them. They are matched by file name.
3. Click a model or category to tick it. Ticking a category ticks every model in it.
4. Check the **Position** columns (mm / degrees). Double-click a model to override its
   position or choose its IFC file by hand.
5. Click **Export merged IFC...**.

## How it works

- **Reading the SMC** (`smc_java.py`): Solibri Office stores the project as a ZIP
  that holds a Java object stream. Each submodel in it is an `SModel` with:
  - `shortName`: the model code (A, B, C, ...);
  - `externalFiles['IFC']`: the path of the source IFC;
  - `coordinateSystem.matrix`: the placement you set in Solibri (row-major 4x4,
    translation in mm; empty if the model was not moved);
  - property `Additional Data / Categories`: the category shown in the tree.
- **Fallback** (`smc_reader.py`): for other SMC layouts, every embedded IFC (`.ifc`, `.ifczip`, or any entry starting with `ISO-10303-21`)
  becomes a model. XML metadata is searched for the model name and its placement
  (4x4/3x4 matrix, translation, rotation). IFC paths mentioned in the metadata
  but not embedded are listed under *External references* (it looks next to the
  SMC for them; otherwise choose the file with a double-click).
- **Merging** (`ifc_merge.py`): each model's root placements are made relative
  to a new placement holding the Solibri transform, so the model moves as one
  block and its own coordinates stay intact. Everything is merged under a
  single `IfcProject`, and duplicate GlobalIds are replaced.

## Limitations / important

- **The SMC format is not publicly documented.** The reader was built from a
  Solibri Office SMC sample. If another Solibri version gives no models or wrong
  positions, click **Inspect SMC** and share the report.
- Use the same IFC files that were loaded into Solibri. The Solibri placement is
  applied on top of the IFC's own coordinates.
- All selected models must use the same IFC schema (e.g. all IFC4). Models
  with another schema are skipped (shown in the log).
- Models with different length units are merged, but not rescaled.
- Rotation editing in the GUI is about the Z axis only. Full 3D matrices read
  from the SMC are applied as-is.
- A model with more than one category is listed under its first category.

## Tests

```bash
pip install pytest
python -m pytest tests
```

## Optional: a standalone .exe

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name SMC-to-IFC-Merge app.py
```
