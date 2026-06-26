"""
mod_backup_manager.py

Snapshot backup / restore tools for StateForge.

Backups are stored inside the selected mod folder under:
    .stateforge_snapshots/

The snapshot folder is excluded from snapshots so backups do not recursively
zip themselves into a hungry little archive ouroboros.
"""

from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from pathlib import Path

from loading_screen import LoadingScreen
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader, apply_window_chrome, bring_to_front,
    style_stateforge_ttk, log_exception, HelpBox, add_tooltip,
)

SNAPSHOT_DIR_NAME = ".stateforge_snapshots"


def snapshot_dir(mod_root: Path) -> Path:
    return mod_root / SNAPSHOT_DIR_NAME


def _snapshot_name(mod_root: Path, label: str | None = None) -> str:
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    clean_label = ""
    if label:
        clean_label = "_" + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label.strip())[:48]
    mod_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in mod_root.name) or "mod"
    return f"{mod_name}_snapshot_{stamp}{clean_label}.zip"


def list_snapshots(mod_root: Path) -> list[Path]:
    folder = snapshot_dir(mod_root)
    if not folder.exists():
        return []
    try:
        return sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def create_snapshot(mod_root: Path, label: str | None = None, progress=None) -> Path:
    if not mod_root.exists():
        raise FileNotFoundError(f"Mod folder does not exist: {mod_root}")
    out_dir = snapshot_dir(mod_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / _snapshot_name(mod_root, label)
    files: list[Path] = []
    for p in mod_root.rglob("*"):
        if SNAPSHOT_DIR_NAME in p.parts:
            continue
        if p.is_file():
            files.append(p)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, path in enumerate(files):
            if progress and i % 25 == 0:
                progress(f"Backing up {path.name}... {i}/{len(files)}", i / max(1, len(files)))
            rel = path.relative_to(mod_root)
            zf.write(path, rel.as_posix())
    if progress:
        progress("Snapshot complete.", 1.0)
    return out_path


def restore_snapshot(mod_root: Path, snapshot_path: Path, progress=None) -> None:
    if not snapshot_path.exists():
        raise FileNotFoundError(f"Snapshot does not exist: {snapshot_path}")
    if not mod_root.exists():
        raise FileNotFoundError(f"Mod folder does not exist: {mod_root}")
    keep_dir = snapshot_dir(mod_root)
    with tempfile.TemporaryDirectory(prefix="stateforge_restore_") as tmp:
        tmp_path = Path(tmp)
        if progress:
            progress("Extracting snapshot to a temporary folder...", 0.12)
        with zipfile.ZipFile(snapshot_path, "r") as zf:
            zf.extractall(tmp_path)
        existing = list(mod_root.iterdir())
        for i, p in enumerate(existing):
            if p.resolve() == keep_dir.resolve():
                continue
            if progress and i % 10 == 0:
                progress(f"Clearing current mod folder... {i}/{len(existing)}", 0.18 + 0.25 * (i / max(1, len(existing))))
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
        extracted = list(tmp_path.rglob("*"))
        for i, src in enumerate(extracted):
            if progress and i % 25 == 0:
                progress(f"Restoring {src.name}... {i}/{len(extracted)}", 0.45 + 0.5 * (i / max(1, len(extracted))))
            rel = src.relative_to(tmp_path)
            dst = mod_root / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
    if progress:
        progress("Restore complete.", 1.0)


def open_folder_in_file_manager(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:  # noqa: BLE001
        raise OSError(f"Could not open folder: {exc}") from exc


class ModBackupManager(tk.Toplevel):
    def __init__(self, parent, mod_folder: str):
        super().__init__(parent)
        self.mod_root = Path(mod_folder)
        apply_window_chrome(self, "STATEFORGE // MOD BACKUPS")
        style_stateforge_ttk(self)
        self.geometry("860x620")
        self.minsize(720, 520)
        self._build()
        self._populate()
        bring_to_front(self)

    def _build(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        top = tk.Frame(self, bg=PALETTE.bg_void, padx=24, pady=18)
        top.pack(fill="x")
        tk.Label(top, text="MOD SNAPSHOT BACKUPS", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(20, "bold")).pack(anchor="w")
        tk.Label(top, text=str(self.mod_root), bg=PALETTE.bg_void, fg=PALETTE.text_secondary,
                 font=font(9), wraplength=780, justify="left").pack(anchor="w", pady=(4, 0))
        HelpBox(
            top,
            "Snapshot backups",
            "Snapshots are zip copies of the mod folder, stored in .stateforge_snapshots. Restore replaces current mod files with the selected snapshot.",
            bg=PALETTE.bg_void,
            wraplength=740,
            compact=True,
        ).pack(fill="x", pady=(10, 0))

        body = tk.PanedWindow(self, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 18))
        left = tk.Frame(body, bg=PALETTE.bg_panel)
        right = tk.Frame(body, bg=PALETTE.bg_void)
        body.add(left, minsize=320, width=420)
        body.add(right, minsize=320, width=400)

        SectionHeader(left, "Available snapshots", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(10, 6))
        wrap = tk.Frame(left, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.listbox = tk.Listbox(wrap, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                                  selectbackground=PALETTE.accent_dim, selectforeground=PALETTE.text_primary,
                                  relief="flat", highlightthickness=0, font=font(9))
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.listbox.yview, style="StateForge.Vertical.TScrollbar")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        add_tooltip(self.listbox, "Select a snapshot before restoring. Newest snapshots normally appear at the top.")

        SectionHeader(right, "Actions", bg=PALETTE.bg_void).pack(fill="x", padx=10, pady=(10, 10))
        FancyButton(right, text="CREATE BACKUP SNAPSHOT", command=self._create_snapshot,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=46, font_size=10,
                    tooltip="Create a timestamped zip backup of the current mod folder.").pack(fill="x", padx=10, pady=(0, 10))
        FancyButton(right, text="RESTORE SELECTED SNAPSHOT", command=self._restore_selected,
                    bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                    border_color=PALETTE.accent_danger, height_px=46, font_size=10,
                    tooltip="Replace the current mod files with the selected snapshot.").pack(fill="x", padx=10, pady=(0, 10))
        FancyButton(right, text="OPEN MOD DIRECTORY", command=lambda: self._open_dir(self.mod_root),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=40, font_size=9,
                    tooltip="Open the selected mod folder in the file manager.").pack(fill="x", padx=10, pady=(0, 10))
        FancyButton(right, text="OPEN BACKUP FOLDER", command=lambda: self._open_dir(snapshot_dir(self.mod_root)),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=40, font_size=9,
                    tooltip="Open .stateforge_snapshots for manual inspection or sharing.").pack(fill="x", padx=10, pady=(0, 10))
        self.info = tk.Label(right, text="Restore replaces the current mod folder contents with the selected snapshot. Snapshot files are kept.",
                             bg=PALETTE.bg_void, fg=PALETTE.text_dim, font=font(9), wraplength=360, justify="left")
        self.info.pack(fill="x", padx=10, pady=(12, 0))

    def _populate(self):
        self.snapshots = list_snapshots(self.mod_root)
        self.listbox.delete(0, "end")
        for p in self.snapshots:
            try:
                stat = p.stat()
                size_mb = stat.st_size / (1024 * 1024)
                stamp = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                self.listbox.insert("end", f"{stamp} · {size_mb:.1f} MB · {p.name}")
            except OSError:
                self.listbox.insert("end", p.name)
        if not self.snapshots:
            self.listbox.insert("end", "No snapshots yet.")

    def _selected_snapshot(self) -> Path | None:
        sel = self.listbox.curselection()
        if not sel or not self.snapshots:
            return None
        idx = sel[0]
        if idx >= len(self.snapshots):
            return None
        return self.snapshots[idx]

    def _create_snapshot(self):
        label = simpledialog.askstring("Snapshot Label", "Optional label for this backup:", parent=self)
        def work(progress):
            return create_snapshot(self.mod_root, label, progress=progress)
        holder = LoadingScreen.run_blocking(self, "Creating mod backup", work,
                                            hint="StateForge zips the current mod folder and excludes old snapshots.")
        if holder.cancelled:
            return
        if holder.error:
            log_exception("Creating mod snapshot", holder.error, holder.traceback_text)
            messagebox.showerror("Backup Failed", f"{type(holder.error).__name__}: {holder.error}")
            return
        self._populate()
        messagebox.showinfo("Backup Created", f"Snapshot created:\n{holder.result}")

    def _restore_selected(self):
        snap = self._selected_snapshot()
        if not snap:
            messagebox.showwarning("No Snapshot Selected", "Select a snapshot first.")
            return
        warning = (
            "Restoring this snapshot will replace the current mod folder contents.\n\n"
            "Any current progress not included in the snapshot will be lost.\n\n"
            f"Restore this snapshot?\n{snap.name}"
        )
        if not messagebox.askyesno("Restore Snapshot?", warning):
            return
        # Safety snapshot before restore.
        if messagebox.askyesno("Safety Backup First?", "Create a safety backup of the current mod before restoring?"):
            try:
                create_snapshot(self.mod_root, "before_restore")
            except Exception as exc:  # noqa: BLE001
                if not messagebox.askyesno("Safety Backup Failed", f"Safety backup failed: {exc}\n\nRestore anyway?"):
                    return
        def work(progress):
            restore_snapshot(self.mod_root, snap, progress=progress)
            return True
        holder = LoadingScreen.run_blocking(self, "Restoring snapshot", work,
                                            hint="Current files are replaced from the selected snapshot. Snapshot archives are kept.")
        if holder.cancelled:
            messagebox.showwarning("Restore Cancelled", "Restore was cancelled. Check the mod folder before launching HOI4.")
            return
        if holder.error:
            log_exception("Restoring mod snapshot", holder.error, holder.traceback_text)
            messagebox.showerror("Restore Failed", f"{type(holder.error).__name__}: {holder.error}")
            return
        self._populate()
        messagebox.showinfo("Restore Complete", "The selected snapshot has been restored.")

    def _open_dir(self, path: Path):
        try:
            open_folder_in_file_manager(path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Could Not Open Folder", str(exc))


def open_mod_backup_manager(parent, mod_folder: str):
    return ModBackupManager(parent, mod_folder)
