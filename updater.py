"""GitHub Releases updater for installed StateForge builds."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from ui_theme import PALETTE, font, FancyButton, apply_window_chrome, bring_to_front
from version import APP_VERSION, UPDATE_API_URL, RELEASES_URL, INSTALLER_ASSET_PREFIX


USER_AGENT = f"StateForge/{APP_VERSION}"
INSTALLER_FLAGS = ["/SP-", "/SILENT", "/NORESTART"]


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    browser_download_url: str
    size: int = 0


@dataclass(frozen=True)
class ReleaseInfo:
    tag_name: str
    name: str
    html_url: str
    body: str
    asset: ReleaseAsset | None

    @property
    def version(self) -> str:
        return self.tag_name.strip().lstrip("vV")


def version_tuple(value: str) -> tuple[int, ...]:
    parts = [p for p in re.split(r"[^0-9]+", value.strip().lstrip("vV")) if p != ""]
    return tuple(int(p) for p in parts) if parts else (0,)


def is_newer_version(remote: str, current: str = APP_VERSION) -> bool:
    left = list(version_tuple(remote))
    right = list(version_tuple(current))
    width = max(len(left), len(right))
    left.extend([0] * (width - len(left)))
    right.extend([0] * (width - len(right)))
    return tuple(left) > tuple(right)


def select_installer_asset(release_json: dict) -> ReleaseAsset | None:
    assets = release_json.get("assets", [])
    if not isinstance(assets, list):
        return None
    candidates: list[ReleaseAsset] = []
    for raw in assets:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name", ""))
        url = str(raw.get("browser_download_url", ""))
        if not name.lower().endswith(".exe") or not url:
            continue
        asset = ReleaseAsset(name=name, browser_download_url=url, size=int(raw.get("size") or 0))
        if name.lower().startswith(INSTALLER_ASSET_PREFIX.lower()):
            candidates.insert(0, asset)
        else:
            candidates.append(asset)
    return candidates[0] if candidates else None


def fetch_latest_release(timeout: int = 15) -> ReleaseInfo:
    request = urllib.request.Request(
        UPDATE_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")
    data = json.loads(payload)
    asset = select_installer_asset(data)
    return ReleaseInfo(
        tag_name=str(data.get("tag_name", "")),
        name=str(data.get("name", "")),
        html_url=str(data.get("html_url", RELEASES_URL)),
        body=str(data.get("body", "")),
        asset=asset,
    )


def download_file(url: str, destination: Path, progress_cb=None, timeout: int = 30) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with destination.open("wb") as out:
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done, total)
    if destination.stat().st_size <= 0:
        raise RuntimeError("Downloaded installer is empty.")
    return destination


def installer_download_path(asset_name: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", asset_name or "StateForgeSetup.exe")
    return Path(tempfile.gettempdir()) / "StateForgeUpdates" / safe


def launch_installer_and_exit(installer_path: Path, parent: tk.Misc | None = None) -> None:
    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(installer_path), *INSTALLER_FLAGS], close_fds=True, creationflags=creationflags)
    if parent is not None:
        try:
            parent.after(300, parent.quit)
            parent.after(450, parent.destroy)
        except tk.TclError:
            pass
    raise SystemExit(0)


class UpdateDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        self.parent = parent
        self.release: ReleaseInfo | None = None
        self.downloaded_path: Path | None = None
        self.queue: queue.Queue[tuple[str, object]] = queue.Queue()

        apply_window_chrome(self, "STATEFORGE // UPDATE")
        self.configure(bg=PALETTE.bg_void)
        self.geometry("620x390")
        self.minsize(560, 340)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        body = tk.Frame(self, bg=PALETTE.bg_void, padx=20, pady=18)
        body.pack(fill="both", expand=True)

        tk.Label(body, text="STATEFORGE UPDATE", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(14, "bold")).pack(anchor="w")
        self.status = tk.Label(
            body,
            text=f"Installed version: {APP_VERSION}\nChecking GitHub Releases...",
            bg=PALETTE.bg_void,
            fg=PALETTE.text_secondary,
            font=font(10),
            justify="left",
            anchor="w",
            wraplength=560,
        )
        self.status.pack(fill="x", pady=(10, 8))

        self.detail = tk.Label(body, text="", bg=PALETTE.bg_void, fg=PALETTE.text_dim,
                               font=font(9), justify="left", anchor="w", wraplength=560)
        self.detail.pack(fill="x")

        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(14, 6))

        btn_row = tk.Frame(body, bg=PALETTE.bg_void)
        btn_row.pack(fill="x", side="bottom", pady=(16, 0))
        self.check_btn = FancyButton(btn_row, text="CHECK AGAIN", command=self._start_check,
                                     bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                                     hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.btn_olive_border,
                                     height_px=36, font_size=9, min_width_px=130)
        self.check_btn.pack(side="left", padx=(0, 8))
        self.download_btn = FancyButton(btn_row, text="DOWNLOAD UPDATE", command=self._start_download,
                                        bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                                        hover_bg=PALETTE.btn_green_hover, border_color=PALETTE.btn_green_border,
                                        height_px=36, font_size=9, min_width_px=170)
        self.download_btn.pack(side="left", padx=(0, 8))
        self.install_btn = FancyButton(btn_row, text="INSTALL NOW", command=self._install,
                                       bg=PALETTE.btn_dark_green, fg=PALETTE.btn_dark_green_text,
                                       hover_bg=PALETTE.btn_dark_green_hover, border_color=PALETTE.btn_dark_green_border,
                                       height_px=36, font_size=9, min_width_px=135)
        self.install_btn.pack(side="left", padx=(0, 8))
        FancyButton(btn_row, text="CLOSE", command=self.destroy,
                    bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                    hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.btn_olive_border,
                    height_px=36, font_size=9, min_width_px=100).pack(side="right")

        self.download_btn.set_enabled(False)
        self.install_btn.set_enabled(False)
        bring_to_front(self)
        self.after(100, self._start_check)
        self.after(100, self._poll)

    def _set_busy(self, busy: bool):
        self.check_btn.set_enabled(not busy)
        if busy:
            self.download_btn.set_enabled(False)
            self.install_btn.set_enabled(False)

    def _start_check(self):
        self._set_busy(True)
        self.progress.configure(value=0)
        self.status.config(text=f"Installed version: {APP_VERSION}\nChecking GitHub Releases...")
        self.detail.config(text="")
        threading.Thread(target=self._check_worker, daemon=True).start()

    def _check_worker(self):
        try:
            release = fetch_latest_release()
            self.queue.put(("checked", release))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, RuntimeError) as exc:
            self.queue.put(("error", f"Update check failed: {type(exc).__name__}: {exc}"))

    def _start_download(self):
        if not self.release or not self.release.asset:
            return
        self._set_busy(True)
        self.progress.configure(value=0)
        self.status.config(text=f"Downloading StateForge {self.release.version}...")
        threading.Thread(target=self._download_worker, daemon=True).start()

    def _download_worker(self):
        assert self.release and self.release.asset
        dest = installer_download_path(self.release.asset.name)

        def progress(done: int, total: int):
            self.queue.put(("progress", (done, total)))

        try:
            path = download_file(self.release.asset.browser_download_url, dest, progress)
            self.queue.put(("downloaded", path))
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            self.queue.put(("error", f"Download failed: {type(exc).__name__}: {exc}"))

    def _install(self):
        if self.downloaded_path is None:
            return
        self.status.config(text="Launching installer. StateForge will close so files can be replaced.")
        launch_installer_and_exit(self.downloaded_path, self.parent)

    def _poll(self):
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "checked":
                    self._handle_checked(payload)  # type: ignore[arg-type]
                elif kind == "progress":
                    done, total = payload  # type: ignore[misc]
                    pct = int((done / total) * 100) if total else 0
                    self.progress.configure(value=max(0, min(100, pct)))
                    if total:
                        self.detail.config(text=f"{done // 1024 // 1024} MB / {total // 1024 // 1024} MB")
                    else:
                        self.detail.config(text=f"{done // 1024 // 1024} MB downloaded")
                elif kind == "downloaded":
                    self.downloaded_path = payload  # type: ignore[assignment]
                    self._set_busy(False)
                    self.progress.configure(value=100)
                    self.status.config(text="Download complete. Press INSTALL NOW to update StateForge.")
                    self.download_btn.set_enabled(False)
                    self.install_btn.set_enabled(True)
                elif kind == "error":
                    self._set_busy(False)
                    self.status.config(text=str(payload))
                    self.detail.config(text=f"Manual downloads: {RELEASES_URL}")
        except queue.Empty:
            pass
        try:
            exists = self.winfo_exists()
        except tk.TclError:
            return
        if exists:
            self.after(120, self._poll)

    def _handle_checked(self, release: ReleaseInfo):
        self.release = release
        self._set_busy(False)
        if not release.tag_name:
            self.status.config(text="GitHub did not return a valid release.")
            self.detail.config(text=f"Manual downloads: {RELEASES_URL}")
            return
        if not is_newer_version(release.version, APP_VERSION):
            self.status.config(text=f"StateForge is up to date.\nInstalled: {APP_VERSION}\nLatest: {release.version}")
            self.detail.config(text=release.html_url)
            return
        if release.asset is None:
            self.status.config(text=f"StateForge {release.version} is available, but no installer EXE asset was found.")
            self.detail.config(text=f"Expected an asset like {INSTALLER_ASSET_PREFIX}-{release.version}.exe\n{release.html_url}")
            return
        self.status.config(text=f"StateForge {release.version} is available.\nInstalled: {APP_VERSION}")
        self.detail.config(text=f"Installer: {release.asset.name}\n{release.html_url}")
        self.download_btn.set_enabled(True)


def open_update_dialog(parent: tk.Misc) -> UpdateDialog:
    return UpdateDialog(parent)


def auto_check_for_updates(parent: tk.Misc, *, delay_ms: int = 3500) -> None:
    """Silent startup check; opens the updater only when a newer installer exists."""

    def start_check():
        def worker():
            try:
                release = fetch_latest_release(timeout=10)
                if not release.asset or not is_newer_version(release.version, APP_VERSION):
                    return
            except Exception:
                return

            try:
                parent.after(0, lambda: UpdateDialog(parent))
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    try:
        parent.after(delay_ms, start_check)
    except tk.TclError:
        pass
