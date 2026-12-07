# SMC to IFC Merge

A small desktop tool that opens a Solibri `.smc` file, shows its submodels in a
tree, lets you tick the ones you want and exports them as **one merged IFC**.
Each model's position in Solibri is applied as its new position in the IFC.

## Install

Needs Python 3.10+ (tkinter is included with the standard Windows/macOS installers).

```bash
pip install -r requirements.txt
```

## Run

```bash
python app.py
```

1. **Browse...** to pick an `.smc` file. The models appear in a tree.
2. Click a model or folder to tick it. Ticking a folder ticks everything inside it.
3. Check the **Position** columns. Double-click a model to correct its position
   (X, Y, Z, rotation about Z) or to point it at an external IFC file.
4. Set **SMC position unit** (`m` or `mm`). This is the unit of the positions shown/entered.
5. Click **Export merged IFC...**.

## How it works

- **Reading the SMC** (`smc_reader.py`): the SMC is opened as a ZIP container.
  Every embedded IFC (`.ifc`, `.ifczip`, or any entry starting with `ISO-10303-21`)
  becomes a model. XML metadata is searched for the model name and its placement
  (4x4/3x4 matrix, translation, rotation). IFC paths mentioned in the metadata
  but not embedded are listed under *External references* (it looks next to the
  SMC for them; otherwise choose the file with a double-click).
- **Merging** (`ifc_merge.py`): each model's root placements are made relative
  to a new placement holding the Solibri transform, so the model moves as one
  block and its own coordinates stay intact. Everything is merged under a
  single `IfcProject`, and duplicate GlobalIds are replaced.

## Limitations / important

- **The SMC format is not publicly documented.** Detection of positions is a
  best-effort heuristic and is marked `auto ... (verify!)` in the tree. If models
  or positions are not found, click **Inspect SMC**, save the report and share
  it (or a sample SMC) so the reader can be tuned to your Solibri version.
- If your SMC does not contain the original IFCs, point each model to its
  source IFC with a double-click.
- All selected models must use the same IFC schema (e.g. all IFC4). Models
  with another schema are skipped (shown in the log).
- Models with different length units are merged, but not rescaled.
- Rotation editing in the GUI is about the Z axis only. Full 3D matrices read
  from the SMC are applied as-is.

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
