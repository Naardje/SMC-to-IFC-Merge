"""SMC -> merged IFC: simple GUI.

1. Choose an SMC file -> the submodels appear in a tree.
2. Click to tick/untick models (ticking a folder ticks everything inside it).
3. Double-click a model to check/override its position or IFC source.
4. Click 'Export merged IFC'.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from smc_reader import (SmcModel, inspect_smc, matrix_from_xyz_rz, read_smc,
                        relocate_ifcs, xyz_rz_from_matrix)

CHECK, UNCHECK = "☑", "☐"
MM = 1000.0  # positions are kept in metres internally and shown in mm


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SMC to IFC Merge")
        self.geometry("1000x650")
        self.smc_path = tk.StringVar()
        self.models: dict[str, SmcModel] = {}  # tree item id -> model
        self.checked: set[str] = set()
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        top = ttk.Frame(self, padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="SMC file:").pack(side="left")
        ttk.Entry(top, textvariable=self.smc_path).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(top, text="Browse...", command=self.choose_smc).pack(side="left")
        ttk.Button(top, text="Load", command=self.load).pack(side="left", padx=2)
        ttk.Button(top, text="Inspect SMC", command=self.inspect).pack(side="left")
        ttk.Button(top, text="IFC folder...", command=self.choose_ifc_folder).pack(side="left", padx=2)

        mid = ttk.Frame(self, padding=(6, 0))
        mid.pack(fill="both", expand=True)
        cols = ("code", "pos", "rot", "source", "tsrc")
        self.tree = ttk.Treeview(mid, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="Model")
        self.tree.heading("code", text="Code")
        self.tree.heading("pos", text="Position X, Y, Z (mm)")
        self.tree.heading("rot", text="Rot Z (°)")
        self.tree.heading("source", text="IFC source")
        self.tree.heading("tsrc", text="Position from")
        self.tree.column("#0", width=260)
        self.tree.column("code", width=45, anchor="center")
        self.tree.column("pos", width=200)
        self.tree.column("rot", width=70, anchor="e")
        self.tree.column("source", width=250)
        self.tree.column("tsrc", width=200)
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
        self.export_btn = ttk.Button(bar, text="Export merged IFC...", command=self.export)
        self.export_btn.pack(side="right")

        self.log = tk.Text(self, height=8, state="disabled")
        self.log.pack(fill="x", padx=6, pady=(0, 6))

    def write_log(self, msg):
        def do():
            self.log.configure(state="normal")
            self.log.insert("end", msg + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        self.after(0, do)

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
        self.write_log(f"Loading {path} ... (large SMC files can take a while)")
        self.config(cursor="watch")

        def work():
            try:
                models = read_smc(path, log=self.write_log)
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                self.after(0, lambda: (self.config(cursor=""),
                                       messagebox.showerror("Could not read SMC", msg)))
                return
            self.after(0, lambda: (self.config(cursor=""), self.show_models(path, models)))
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
        self.write_log(f"{len(models)} model(s) found in {path}")
        missing = [m for m in models if not (m.entry or m.external_path)]
        if missing:
            self.write_log(f"{len(missing)} IFC file(s) not found at their stored path. "
                           "Use 'IFC folder...' to point to the folder with the IFCs.")
        if not models:
            messagebox.showwarning(
                "No models",
                "No IFC models were found in this SMC.\n"
                "Use 'Inspect SMC' to see what the file contains.")

    def refresh_item(self, iid):
        m = self.models[iid]
        x, y, z, rz = xyz_rz_from_matrix(m.matrix)
        mark = CHECK if iid in self.checked else UNCHECK
        self.tree.item(iid, text=f"{mark} {m.name}",
                       values=(m.short_name or "", f"{x * MM:.1f}, {y * MM:.1f}, {z * MM:.1f}", f"{rz:.3f}",
                               m.source_label, m.transform_source))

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
        if not iid:
            return
        elem = self.tree.identify_element(event.x, event.y)
        if "indicator" in elem:  # expand/collapse triangle
            return
        state = not self.tree.item(iid, "text").startswith(CHECK)
        self._set_checked(iid, state)

    def set_all(self, state):
        for iid in self.tree.get_children():
            self._set_checked(iid, state)

    def on_double(self, event):
        iid = self.tree.identify_row(event.y)
        if iid in self.models:
            EditDialog(self, self.models[iid], lambda: self.refresh_item(iid))

    def choose_ifc_folder(self):
        if not self.models:
            messagebox.showinfo("IFC folder", "Load an SMC first.")
            return
        d = filedialog.askdirectory(title="Folder containing the IFC files")
        if not d:
            return
        n = relocate_ifcs(list(self.models.values()), d)
        for iid in self.models:
            self.refresh_item(iid)
        left = sum(1 for m in self.models.values() if not (m.entry or m.external_path))
        self.write_log(f"{n} IFC file(s) found in {d}; {left} still missing")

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
            p = filedialog.asksaveasfilename(defaultextension=".txt",
                                             initialfile="smc_inspection.txt")
            if p:
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(report)
        ttk.Button(win, text="Save report...", command=save).pack(pady=4)

    def export(self):
        sel = [self.models[i] for i in self.models if i in self.checked]
        if not sel:
            messagebox.showwarning("Nothing selected", "Tick at least one model.")
            return
        missing = [m.name for m in sel if not (m.entry or m.external_path)]
        if missing:
            messagebox.showerror("IFC missing",
                                 "No IFC source for:\n" + "\n".join(missing) +
                                 "\n\nUse 'IFC folder...' or double-click the model to choose an IFC file.")
            return
        out = filedialog.asksaveasfilename(defaultextension=".ifc",
                                           filetypes=[("IFC", "*.ifc")],
                                           initialfile=os.path.splitext(os.path.basename(self.smc_path.get()))[0] + "_merged.ifc")
        if not out:
            return
        self.export_btn.state(["disabled"])

        def work():
            try:
                from ifc_merge import merge
                merge(sel, self.smc_path.get(), out, log=self.write_log)
                self.after(0, lambda: messagebox.showinfo("Done", f"Exported to:\n{out}"))
            except Exception as exc:  # noqa: BLE001
                self.write_log(f"ERROR: {exc}")
                self.after(0, lambda: messagebox.showerror("Export failed", str(exc)))
            finally:
                self.after(0, lambda: self.export_btn.state(["!disabled"]))
        threading.Thread(target=work, daemon=True).start()


class EditDialog(tk.Toplevel):
    def __init__(self, master, model: SmcModel, on_save):
        super().__init__(master)
        self.title(f"Model: {model.name}")
        self.model, self.on_save = model, on_save
        x, y, z, rz = xyz_rz_from_matrix(model.matrix)
        self.vars = {k: tk.StringVar(value=f"{v:.3f}") for k, v in
                     zip(("X (mm)", "Y (mm)", "Z (mm)", "Rot Z (°)"), (x * MM, y * MM, z * MM, rz))}
        self.ext = tk.StringVar(value=model.external_path or "")
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both")
        ttk.Label(f, text=f"Original IFC: {model.original_path or '-'}").grid(row=9, column=0, columnspan=3, sticky="w")
        ttk.Label(f, text=f"Position from: {model.transform_source}").grid(row=0, column=0, columnspan=3, sticky="w")
        for r, (k, v) in enumerate(self.vars.items(), 1):
            ttk.Label(f, text=k).grid(row=r, column=0, sticky="w")
            ttk.Entry(f, textvariable=v, width=20).grid(row=r, column=1, sticky="w")
        ttk.Label(f, text="External IFC (overrides embedded):").grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Entry(f, textvariable=self.ext, width=50).grid(row=7, column=0, columnspan=2)
        ttk.Button(f, text="...", command=self.pick).grid(row=7, column=2)
        ttk.Button(f, text="Save", command=self.save).grid(row=8, column=1, sticky="e", pady=10)
        self.transient(master)
        self.grab_set()

    def pick(self):
        p = filedialog.askopenfilename(filetypes=[("IFC", "*.ifc *.ifczip"), ("All files", "*.*")])
        if p:
            self.ext.set(p)

    def save(self):
        try:
            x, y, z, rz = (float(self.vars[k].get().replace(",", ".")) for k in self.vars)
            x, y, z = x / MM, y / MM, z / MM
        except ValueError:
            messagebox.showerror("Error", "Enter numbers.", parent=self)
            return
        old = xyz_rz_from_matrix(self.model.matrix)
        if any(abs(a - b) > 1e-6 for a, b in zip(old, (x, y, z, rz))):
            self.model.matrix = matrix_from_xyz_rz(x, y, z, rz)
            self.model.transform_source = "manual"
        self.model.external_path = self.ext.get() or None
        self.on_save()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
