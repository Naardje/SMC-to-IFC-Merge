"""SMC -> merged IFC: simple GUI.

1. Choose an SMC file -> the submodels appear in a tree, grouped by category.
2. Click to tick/untick models (ticking a category ticks everything inside it).
3. Double-click a model to check/override its position.
4. Click 'Export merged IFC'.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from smc_reader import (SmcModel, inspect_smc, matrix_from_xyz_rz, read_smc,
                        xyz_rz_from_matrix)

CHECK, UNCHECK = "☑", "☐"
MM = 1000.0  # positions are kept in metres internally and shown in mm
SCHEMAS = ("IFC4", "IFC2X3")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SMC to IFC Merge")
        self.geometry("1050x680")
        self.smc_path = tk.StringVar()
        self.schema = tk.StringVar(value="IFC4")
        self.status = tk.StringVar(value="Choose an SMC file.")
        self.models: dict[str, SmcModel] = {}  # tree item id -> model
        self.checked: set[str] = set()
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        top = ttk.Frame(self, padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="SMC file:").pack(side="left")
        ttk.Entry(top, textvariable=self.smc_path).pack(side="left", fill="x", expand=True, padx=4)
        self.browse_btn = ttk.Button(top, text="Browse...", command=self.choose_smc)
        self.browse_btn.pack(side="left")
        self.load_btn = ttk.Button(top, text="Load", command=self.load)
        self.load_btn.pack(side="left", padx=2)
        ttk.Button(top, text="Inspect SMC", command=self.inspect).pack(side="left")

        mid = ttk.Frame(self, padding=(6, 0))
        mid.pack(fill="both", expand=True)
        cols = ("code", "pos", "rot", "tsrc")
        self.tree = ttk.Treeview(mid, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="Model")
        self.tree.heading("code", text="Code")
        self.tree.heading("pos", text="Position X, Y, Z (mm)")
        self.tree.heading("rot", text="Rot Z (°)")
        self.tree.heading("tsrc", text="Position from")
        self.tree.column("#0", width=420)
        self.tree.column("code", width=50, anchor="center")
        self.tree.column("pos", width=230)
        self.tree.column("rot", width=80, anchor="e")
        self.tree.column("tsrc", width=160)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<Double-1>", self.on_double)

        bar = ttk.Frame(self, padding=6)
        bar.pack(fill="x")
        ttk.Button(bar, text="Select all", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(bar, text="Select none", command=lambda: self.set_all(False)).pack(side="left", padx=4)
        ttk.Label(bar, text="IFC schema:").pack(side="left", padx=(16, 2))
        ttk.Combobox(bar, textvariable=self.schema, values=SCHEMAS, width=8,
                     state="readonly").pack(side="left")
        self.export_btn = ttk.Button(bar, text="Export merged IFC...", command=self.export)
        self.export_btn.pack(side="right")

        prog = ttk.Frame(self, padding=(6, 0))
        prog.pack(fill="x")
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=1000)
        self.progress.pack(side="left", fill="x", expand=True)
        ttk.Label(prog, textvariable=self.status, width=40).pack(side="left", padx=6)

        self.log = tk.Text(self, height=8, state="disabled")
        self.log.pack(fill="x", padx=6, pady=6)

    def write_log(self, msg):
        def do():
            self.log.configure(state="normal")
            self.log.insert("end", msg + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        self.after(0, do)

    def progress_callback(self, label):
        """A thread-safe progress callback(fraction 0..1) that updates the bar."""
        state = {"last": -1}

        def cb(frac):
            value = int(max(0.0, min(frac, 1.0)) * 1000)
            if value == state["last"]:
                return
            state["last"] = value
            self.after(0, lambda: (self.progress.configure(value=value),
                                   self.status.set(f"{label} {value / 10:.0f}%")))
        return cb

    def set_busy(self, busy):
        for btn in (self.export_btn, self.load_btn, self.browse_btn):
            btn.state(["disabled"] if busy else ["!disabled"])
        self.config(cursor="watch" if busy else "")

    # ------------------------------------------------------------- actions
    def choose_smc(self):
        p = filedialog.askopenfilename(filetypes=[("Solibri model", "*.smc"), ("All files", "*.*")])
        if p:
            self.smc_path.set(p)
            self.load()

    def load(self):
        path = self.smc_path.get()
        if not os.path.isfile(path):
            messagebox.showerror("Error", "Choose an existing SMC file.")
            return
        self.set_busy(True)
        self.progress.configure(value=0)
        self.write_log(f"Loading {path} ...")
        progress = self.progress_callback("Loading")

        def work():
            try:
                models = read_smc(path, log=self.write_log, progress=progress)
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                self.after(0, lambda: (self.set_busy(False), self.status.set("Loading failed"),
                                       messagebox.showerror("Could not read SMC", msg)))
                return
            self.after(0, lambda: (self.set_busy(False), self.show_models(path, models)))
        threading.Thread(target=work, daemon=True).start()

    def show_models(self, path, models):
        self.tree.delete(*self.tree.get_children())
        self.models.clear()
        self.checked.clear()
        root = self.tree.insert("", "end", text=f"{UNCHECK} {os.path.basename(path)}", open=True)
        folders = {(): root}
        for m in models:
            parent = root
            for depth in range(1, len(m.group) + 1):
                key = tuple(m.group[:depth])
                if key not in folders:
                    folders[key] = self.tree.insert(parent, "end", text=f"{UNCHECK} {key[-1]}", open=True)
                parent = folders[key]
            iid = self.tree.insert(parent, "end", text="")
            self.models[iid] = m
            self.refresh_item(iid)
        self.progress.configure(value=1000)
        self.status.set(f"{len(models)} model(s) loaded")
        self.write_log(f"{len(models)} model(s) found in {path}")
        if not models:
            messagebox.showwarning("No models", "No models were found in this SMC.\n"
                                                "Use 'Inspect SMC' to see what the file contains.")

    def refresh_item(self, iid):
        m = self.models[iid]
        x, y, z, rz = xyz_rz_from_matrix(m.matrix)
        mark = CHECK if iid in self.checked else UNCHECK
        self.tree.item(iid, text=f"{mark} {m.name}",
                       values=(m.short_name or "", f"{x * MM:.1f}, {y * MM:.1f}, {z * MM:.1f}",
                               f"{rz:.3f}", m.transform_source))

    def _set_checked(self, iid, state):
        if iid in self.models:
            (self.checked.add if state else self.checked.discard)(iid)
            self.refresh_item(iid)
        else:
            label = self.tree.item(iid, "text")[2:]
            self.tree.item(iid, text=f"{CHECK if state else UNCHECK} {label}")
        for child in self.tree.get_children(iid):
            self._set_checked(child, state)

    def on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "tree":
            return
        iid = self.tree.identify_row(event.y)
        if not iid or "indicator" in self.tree.identify_element(event.x, event.y):
            return
        self._set_checked(iid, not self.tree.item(iid, "text").startswith(CHECK))

    def set_all(self, state):
        for iid in self.tree.get_children():
            self._set_checked(iid, state)

    def on_double(self, event):
        iid = self.tree.identify_row(event.y)
        if iid in self.models:
            EditDialog(self, self.models[iid], lambda: self.refresh_item(iid))

    def inspect(self):
        path = self.smc_path.get()
        if not os.path.isfile(path):
            messagebox.showerror("Error", "Choose an existing SMC file.")
            return
        report = inspect_smc(path)
        win = tk.Toplevel(self)
        win.title("SMC inspection")
        txt = tk.Text(win, wrap="none")
        txt.insert("1.0", report)
        txt.pack(fill="both", expand=True)

        def save():
            p = filedialog.asksaveasfilename(defaultextension=".txt", initialfile="smc_inspection.txt")
            if p:
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(report)
        ttk.Button(win, text="Save report...", command=save).pack(pady=4)

    def export(self):
        sel = [self.models[i] for i in self.models if i in self.checked]
        if not sel:
            messagebox.showwarning("Nothing selected", "Tick at least one model.")
            return
        native = all(m.smodel is not None for m in sel)
        if not native:
            missing = [m.name for m in sel if not (m.entry or m.external_path)]
            if missing:
                messagebox.showerror("IFC missing", "No IFC source for:\n" + "\n".join(missing))
                return
        stem = os.path.splitext(os.path.basename(self.smc_path.get()))[0]
        out = filedialog.asksaveasfilename(defaultextension=".ifc", filetypes=[("IFC", "*.ifc")],
                                           initialfile=stem + "_merged.ifc")
        if not out:
            return
        self.set_busy(True)
        self.progress.configure(value=0)
        progress = self.progress_callback("Exporting")
        schema = self.schema.get()

        def work():
            try:
                if native:
                    from smc_export import export_models
                    export_models(sel, out, schema=schema, log=self.write_log,
                                  progress=progress, project_name=stem)
                else:  # SMC that embeds IFC files: merge those
                    from ifc_merge import merge
                    merge(sel, self.smc_path.get(), out, log=self.write_log)
                    progress(1.0)
                self.after(0, lambda: (self.status.set("Export done"),
                                       messagebox.showinfo("Done", f"Exported to:\n{out}")))
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                self.write_log(f"ERROR: {msg}")
                self.after(0, lambda: (self.status.set("Export failed"),
                                       messagebox.showerror("Export failed", msg)))
            finally:
                self.after(0, lambda: self.set_busy(False))
        threading.Thread(target=work, daemon=True).start()


class EditDialog(tk.Toplevel):
    def __init__(self, master, model: SmcModel, on_save):
        super().__init__(master)
        self.title(f"Model: {model.name}")
        self.model, self.on_save = model, on_save
        x, y, z, rz = xyz_rz_from_matrix(model.matrix)
        self.vars = {k: tk.StringVar(value=f"{v:.3f}") for k, v in
                     zip(("X (mm)", "Y (mm)", "Z (mm)", "Rot Z (°)"), (x * MM, y * MM, z * MM, rz))}
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both")
        ttk.Label(f, text=f"Position from: {model.transform_source}").grid(
            row=0, column=0, columnspan=2, sticky="w")
        for r, (k, v) in enumerate(self.vars.items(), 1):
            ttk.Label(f, text=k).grid(row=r, column=0, sticky="w")
            ttk.Entry(f, textvariable=v, width=20).grid(row=r, column=1, sticky="w")
        ttk.Label(f, text=f"Original IFC: {model.original_path or '-'}").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(f, text="Save", command=self.save).grid(row=7, column=1, sticky="e", pady=10)
        self.transient(master)
        self.grab_set()

    def save(self):
        try:
            x, y, z, rz = (float(self.vars[k].get().replace(",", ".")) for k in self.vars)
        except ValueError:
            messagebox.showerror("Error", "Enter numbers.", parent=self)
            return
        x, y, z = x / MM, y / MM, z / MM
        old = xyz_rz_from_matrix(self.model.matrix)
        if any(abs(a - b) > 1e-6 for a, b in zip(old, (x, y, z, rz))):
            self.model.matrix = matrix_from_xyz_rz(x, y, z, rz)
            self.model.transform_source = "manual"
        self.on_save()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
