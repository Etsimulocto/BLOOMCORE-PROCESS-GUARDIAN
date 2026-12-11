# =============================================================================
# BLOOMCORE PROCESS GUARDIAN
# File: app.py
# Version: 0.1.0
# Platforms: Windows / Linux (including Raspberry Pi OS)
# Purpose: Local-only READ-ONLY process and performance dashboard.
# Rule: Never terminate processes or alter operating-system configuration.
# =============================================================================

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import re
import sys
import sqlite3
import time
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, timezone

import psutil

APP_DIR = Path.home() / ".bloomcore-process-guardian"
APP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = APP_DIR / "guardian.db"
DEVICE_PREFIX = "WIN" if os.name == "nt" else "PI"
SAMPLE_MS = 2000
CPU_ALERT_PERCENT = 90.0
CPU_ALERT_SECONDS = 12
BURST_THRESHOLD = 12
BURST_WINDOW_SECONDS = 4
ALERT_COOLDOWN_SECONDS = 120


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stable_identity(name: str, exe: str) -> str:
    # Initial stable ID key. A path change will create a new identity for review.
    return hashlib.sha256((exe or "unknown:" + name).casefold().encode("utf-8")).hexdigest()


def safe_process_info(proc: psutil.Process) -> dict | None:
    try:
        with proc.oneshot():
            name = proc.name()
            exe = proc.exe()
            created = proc.create_time()
            memory = proc.memory_info().rss
            cpu = proc.cpu_percent(None)
            parent = proc.ppid()
        return {"pid": proc.pid, "name": name, "exe": exe,
                "created": created, "memory": memory, "cpu": cpu, "ppid": parent}
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return None


class Store:
    def __init__(self) -> None:
        self.db = sqlite3.connect(DB_PATH)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS programs (
          identity TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
          path TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Unknown',
          notify INTEGER NOT NULL DEFAULT 1, first_seen TEXT NOT NULL,
          last_seen TEXT NOT NULL)""")
        # Additive migration; preserve existing IDs and approval settings.
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(programs)")}
        if "category" not in columns:
            self.db.execute("ALTER TABLE programs ADD COLUMN category TEXT NOT NULL DEFAULT 'Application'")
        self.db.execute("""CREATE TABLE IF NOT EXISTS events (
          event_id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
          severity TEXT NOT NULL, label TEXT NOT NULL, details TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        self.db.commit()

    def get_setting(self, key: str, default: str) -> str:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
        self.db.commit()

    def program(self, entry: dict) -> dict:
        identity = stable_identity(entry["name"], entry["exe"])
        row = self.db.execute("SELECT id,status,notify,category,first_seen FROM programs WHERE identity=?",
                              (identity,)).fetchone()
        if row is None:
            next_id = self.db.execute(
                "SELECT COUNT(*) FROM programs WHERE id LIKE ?", (DEVICE_PREFIX + "-%",)
            ).fetchone()[0] + 1
            # Avoid reusing an ID even if an existing row was deleted.
            while self.db.execute("SELECT 1 FROM programs WHERE id=?",
                                  (f"{DEVICE_PREFIX}-{next_id:05d}",)).fetchone():
                next_id += 1
            row = (f"{DEVICE_PREFIX}-{next_id:05d}", "Unknown", 1, "Application", utc_now())
            self.db.execute("""INSERT INTO programs
                (identity,id,name,path,status,notify,first_seen,last_seen)
                VALUES (?,?,?,?,?,?,?,?)""",
                (identity, row[0], entry["name"], entry["exe"], row[1],
                 row[2], utc_now(), utc_now()))
        else:
            self.db.execute("UPDATE programs SET last_seen=? WHERE identity=?",
                            (utc_now(), identity))
        self.db.commit()
        return {"identity": identity, "id": row[0], "status": row[1],
                "notify": bool(row[2]), "category": row[3], "first_seen": row[4]}

    def change_program(self, identity: str, field: str, value: str | int) -> None:
        if field not in ("status", "notify", "category"):
            raise ValueError("Unsupported setting")
        self.db.execute(f"UPDATE programs SET {field}=? WHERE identity=?", (value, identity))
        self.db.commit()

    def add_event(self, severity: str, label: str, details: dict) -> None:
        payload = json.dumps(details, ensure_ascii=False)
        self.db.execute("INSERT INTO events (at,severity,label,details) VALUES (?,?,?,?)",
                        (utc_now(), severity, label, payload))
        self.db.commit()
        # Local JSON snapshot for portability and independent review.
        folder = APP_DIR / "snapshots"
        folder.mkdir(exist_ok=True)
        filename = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        (folder / f"{filename}.json").write_text(json.dumps({
            "timestamp": utc_now(), "severity": severity,
            "label": label, "details": details
        }, indent=2), encoding="utf-8")



def load_windows_install_dates() -> list[tuple[str, str]]:
    # InstallDate is optional; may describe an update rather than original install.
    if os.name != "nt":
        return []
    import winreg
    records = []
    keys = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for root, location in keys:
        try:
            with winreg.OpenKey(root, location) as parent:
                for i in range(winreg.QueryInfoKey(parent)[0]):
                    try:
                        with winreg.OpenKey(parent, winreg.EnumKey(parent, i)) as item:
                            def value(name):
                                try:
                                    return str(winreg.QueryValueEx(item, name)[0])
                                except OSError:
                                    return ""
                            date = value("InstallDate")
                            folder = value("InstallLocation").strip(' "')
                            if re.fullmatch(r"\d{8}", date) and len(folder) > 3:
                                normalized = os.path.normcase(os.path.normpath(folder))
                                records.append((normalized.rstrip("\\/") + os.sep,
                                                f"{date[:4]}-{date[4:6]}-{date[6:]}"))
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(records, key=lambda p: len(p[0]), reverse=True)


def get_install_date(exe: str, records: list[tuple[str, str]]) -> str | None:
    if not exe:
        return None
    path = os.path.normcase(os.path.normpath(exe))
    for folder, date in records:
        if path.startswith(folder):
            return date
    return None


def system_metrics() -> dict:
    virtual = psutil.virtual_memory()
    disk = psutil.disk_usage(str(Path.home().anchor or "/"))
    temp = None
    if hasattr(psutil, "sensors_temperatures"):
        try:
            readings = psutil.sensors_temperatures()
            for sensor in ("cpu_thermal", "soc_thermal", "coretemp"):
                if readings.get(sensor):
                    temp = readings[sensor][0].current
                    break
        except (OSError, AttributeError):
            pass
    return {"cpu": psutil.cpu_percent(None), "ram_percent": virtual.percent,
            "ram_used_gb": round(virtual.used / (1024**3), 2),
            "disk_percent": disk.percent,
            "temp_c": temp,
            "uptime_sec": time.time() - psutil.boot_time()}


class Guardian(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("BloomCore Process Guardian 0.2 — READ ONLY")
        self.configure(background="#11151f")
        self._set_dark_style()
        self._mini = None
        self._last_geometry = "1120x690"
        self._set_window_icon()
        self.geometry("1120x690")
        self.minsize(860, 480)
        self.store = Store()
        self.current: dict[str, dict] = {}
        self.sort_column = self.store.get_setting("sort_column", "name")
        self.sort_desc = self.store.get_setting("sort_desc", "0") == "1"
        self.install_dates = load_windows_install_dates()

        self.previous_instances: set[tuple[int, float]] = set()
        self.process_starts: list[float] = []
        self.last_alert: dict[str, float] = {}
        self.cpu_high_since: float | None = None
        self.global_notify = tk.BooleanVar(
            value=self.store.get_setting("global_notify", "1") == "1")
        self.hide_services = tk.BooleanVar(
            value=self.store.get_setting("hide_services", "0") == "1")
        self.stats = tk.StringVar(value="Starting collectors…")
        self.notice = tk.StringVar(value="Read-only. No processes will be changed.")
        self._build_ui()
        # Prime psutil counters so subsequent CPU percentages reflect an interval.
        psutil.cpu_percent(None)
        for process in psutil.process_iter():
            try:
                process.cpu_percent(None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        self.after(SAMPLE_MS, self.sample)

    def _set_window_icon(self) -> None:
        # When packaged as an EXE the icon is embedded; use the same .ico for Tk.
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        candidate = base / "assets" / "guardian.ico"
        if candidate.exists():
            try:
                self.iconbitmap(str(candidate))
            except tk.TclError:
                pass

    def _set_dark_style(self) -> None:
        self.style = ttk.Style(self)
        self.style.theme_use("clam")
        bg, panel, accent, fg, muted = "#11151f", "#1c2535", "#51d6bc", "#e4ecf7", "#9caec0"
        self.style.configure(".", background=bg, foreground=fg, font=("Segoe UI", 10))
        self.style.configure("TFrame", background=bg)
        self.style.configure("TLabel", background=bg, foreground=fg)
        self.style.configure("TButton", background=panel, foreground=fg, padding=(9, 6), relief="flat")
        self.style.map("TButton", background=[("active", "#31445c")])
        self.style.configure("TCheckbutton", background=bg, foreground=fg)
        self.style.map("TCheckbutton", background=[("active", bg)], foreground=[("active", accent)])
        self.style.configure("Treeview", background=panel, fieldbackground=panel,
                             foreground=fg, rowheight=28, borderwidth=0)
        self.style.map("Treeview", background=[("selected", "#17685d")],
                       foreground=[("selected", "#ffffff")])
        self.style.configure("Treeview.Heading", background="#243348", foreground=fg,
                             font=("Segoe UI", 9, "bold"), relief="flat", padding=(6, 7))
        self.style.map("Treeview.Heading", background=[("active", "#36516b")])
        self.style.configure("Vertical.TScrollbar", background="#31445c", troughcolor=bg)

    def shrink_to_button(self) -> None:
        # Pure UI change: collector still runs on the original Tk root.
        if self._mini is not None:
            return
        self._last_geometry = self.geometry()
        self.withdraw()
        mini = tk.Toplevel(self)
        mini.title("Guardian mini")
        mini.geometry("94x70+25+150")
        mini.resizable(False, False)
        mini.configure(bg="#11151f")
        mini.attributes("-topmost", True)
        self._mini = mini
        self._set_mini_icon(mini)
        button = tk.Button(mini, text="🌀  OPEN", command=self.restore_from_button,
                           bg="#1c2535", fg="#51d6bc", activebackground="#31445c",
                           activeforeground="white", relief="flat", font=("Segoe UI", 10, "bold"))
        button.pack(expand=True, fill="both", padx=4, pady=4)
        mini.protocol("WM_DELETE_WINDOW", self.restore_from_button)

    def _set_mini_icon(self, window: tk.Toplevel) -> None:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        candidate = base / "assets" / "guardian.ico"
        if candidate.exists():
            try:
                window.iconbitmap(str(candidate))
            except tk.TclError:
                pass

    def restore_from_button(self) -> None:
        if self._mini is not None:
            self._mini.destroy()
            self._mini = None
        self.deiconify()
        self.geometry(self._last_geometry)
        self.lift()
        self.focus_force()

    def _build_ui(self) -> None:
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="BLOOMCORE  /  PROCESS GUARDIAN",
                  font=("Segoe UI", 15, "bold")).pack(side="left")
        ttk.Button(top, text="◉ Mini", command=self.shrink_to_button).pack(side="right", padx=8)
        ttk.Checkbutton(top, text="Notifications ON", variable=self.global_notify,
                        command=self.save_global_notification).pack(side="right")
        ttk.Checkbutton(top, text="Hide marked services", variable=self.hide_services,
                        command=self.save_hide_services).pack(side="right", padx=16)
        ttk.Label(self, textvariable=self.stats, padding=(12, 5)).pack(fill="x")
        ttk.Label(self, textvariable=self.notice, padding=(12, 4)).pack(fill="x")
        columns = ("id", "name", "pid", "status", "category", "notify", "cpu", "ram",
                   "installed", "first_seen", "started",
                   "runtime", "parent", "path")
        frame = ttk.Frame(self, padding=(10, 4))
        frame.pack(expand=True, fill="both")
        self.table = ttk.Treeview(frame, columns=columns, show="headings",
                                  selectmode="browse")
        widths = {"id": 100, "name": 170, "pid": 70, "status": 90,
                  "category": 125, "notify": 70, "cpu": 70, "ram": 90, "runtime": 100,
                  "installed": 110, "first_seen": 110, "started": 145,
                  "parent": 80, "path": 320}
        for name in columns:
            self.table.heading(name, text=name.upper(), command=lambda col=name: self.sort_by(col))
            self.table.column(name, width=widths[name], minwidth=45, anchor="w")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        buttons = ttk.Frame(self, padding=10)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Mark Safe", command=lambda: self.set_status("Safe")).pack(side="left", padx=3)
        ttk.Button(buttons, text="Review", command=lambda: self.set_status("Review")).pack(side="left", padx=3)
        ttk.Button(buttons, text="Unknown", command=lambda: self.set_status("Unknown")).pack(side="left", padx=3)
        ttk.Button(buttons, text="Mark Windows Service" if os.name == "nt" else "Mark Pi Service",
                   command=self.mark_service).pack(side="left", padx=3)
        ttk.Button(buttons, text="Mark Application",
                   command=self.mark_application).pack(side="left", padx=3)
        ttk.Button(buttons, text="Toggle selected notifications", command=self.toggle_notify).pack(side="left", padx=3)
        ttk.Button(buttons, text="Trace to Root", command=self.trace_to_root).pack(side="right", padx=3)
        ttk.Button(buttons, text="View events", command=self.view_events).pack(side="right", padx=3)
        ttk.Label(self, text="Select a row to change its local classification. No process is ever terminated.",
                  padding=(12, 4)).pack(fill="x")

    def sort_by(self, column: str) -> None:
        if self.sort_column == column:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_column, self.sort_desc = column, False
        self.store.set_setting("sort_column", self.sort_column)
        self.store.set_setting("sort_desc", "1" if self.sort_desc else "0")
        self.redraw_table()

    def sort_value(self, entry: dict):
        col = self.sort_column
        numeric = {"pid": "pid", "parent": "ppid", "cpu": "cpu",
                   "ram": "memory", "started": "created"}
        if col in numeric:
            return entry[numeric[col]]
        if col == "runtime":
            return max(0, time.time() - entry["created"])
        if col == "notify":
            return int(entry["notify"])
        if col == "first_seen":
            return entry["first_seen"]
        if col == "installed":
            return entry["installed"] if entry["installed"] != "N/A" else ""
        return str(entry.get(col, entry["name"])).casefold()

    def trace_to_root(self) -> None:
        entry = self.selected()
        if not entry:
            messagebox.showinfo("Trace to Root", "Select a process first.")
            return
        dialog = tk.Toplevel(self)
        dialog.title(f"Trace to Root — {entry['name']}")
        dialog.geometry("1080x590")
        dialog.configure(bg="#11151f")
        self._set_mini_icon(dialog)
        ttk.Label(dialog, text=f"{entry['id']}  |  {entry['name']}  |  PID {entry['pid']}",
                  font=("Segoe UI", 12, "bold"), padding=12).pack(anchor="w")
        cols = ("pid", "name", "started", "publisher", "signature", "path")
        pane = ttk.Frame(dialog, padding=(12, 4))
        pane.pack(fill="both", expand=True)
        tree = ttk.Treeview(pane, columns=cols, show="tree headings")
        tree.heading("#0", text="Parent chain (expandable)")
        tree.column("#0", width=160, stretch=False)
        widths = {"pid": 75, "name": 150, "started": 150,
                  "publisher": 165, "signature": 115, "path": 390}
        for col in cols:
            tree.heading(col, text=col.upper())
            tree.column(col, width=widths[col], minwidth=60)
        scroll = ttk.Scrollbar(pane, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        info = tk.Text(dialog, height=9, bg="#1c2535", fg="#e4ecf7",
                       insertbackground="#e4ecf7", relief="flat", wrap="word")
        info.pack(fill="x", padx=12, pady=(6, 12))
        lines = [
            "Metadata notes: Started = process creation time; Created/Modified = file timestamps, NOT install dates.",
            "Publisher metadata and signature may be unavailable to this user account.",
            "A current parent chain or matching scheduled task does not prove the historic launch origin.",
            "",
        ]
        chain = []
        try:
            process = psutil.Process(entry["pid"])
            if abs(process.create_time() - entry["created"]) > 1:
                lines.append("PID has been reused; original process no longer exists.")
            else:
                visited = set()
                for _ in range(32):
                    if process.pid in visited:
                        lines.append("Parent loop detected.")
                        break
                    visited.add(process.pid)
                    chain.append(process)
                    try:
                        parent = process.parent()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                        break
                    if parent is None:
                        break
                    process = parent
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError) as exc:
            lines.append(f"Process unavailable: {exc}")

        parent_node = ""
        for proc in reversed(chain):
            try:
                path = proc.exe()
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                path = ""
            try:
                name = proc.name()
                created = proc.create_time()
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                name, created = "Unavailable", 0
            started = datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M:%S") if created >= psutil.boot_time() - 60 else "N/A"
            # File version metadata is a best-effort publisher hint, not a trust verdict.
            publisher = "N/A"
            if path and os.name == "nt":
                try:
                    import ctypes
                    # Publisher is populated only if a later dedicated metadata
                    # collector is present; never guess it from the filename.
                except ImportError:
                    pass
            node = tree.insert(parent_node, "end", text="Process", open=True,
                               values=(proc.pid, name, started, publisher, "Not checked", path or "N/A"))
            parent_node = node
        if chain:
            selected_path = entry["exe"]
            if selected_path:
                try:
                    stat = os.stat(selected_path)
                    lines.append(f"Selected executable: {selected_path}")
                    lines.append("File created: " + datetime.fromtimestamp(stat.st_ctime).isoformat(sep=" ", timespec="seconds"))
                    lines.append("File modified: " + datetime.fromtimestamp(stat.st_mtime).isoformat(sep=" ", timespec="seconds"))
                except OSError as exc:
                    lines.append(f"File timestamps unavailable: {exc}")
                if os.name == "nt":
                    # Read only: retrieve Authenticode and version publisher
                    # metadata for selected executable, not every parent node.
                    quoted = selected_path.replace("'", "''")
                    script = (
                        f"$f='{quoted}'; $s=Get-AuthenticodeSignature -LiteralPath $f; "
                        "$v=(Get-Item -LiteralPath $f).VersionInfo; "
                        "[PSCustomObject]@{Signature=$s.Status.ToString();"
                        "Signer=if($s.SignerCertificate){$s.SignerCertificate.Subject}else{'N/A'};"
                        "Publisher=$v.CompanyName} | ConvertTo-Json -Compress"
                    )
                    try:
                        result = subprocess.run(
                            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=12, creationflags=0x08000000)
                        if result.returncode == 0 and result.stdout.strip():
                            data = json.loads(result.stdout)
                            lines.append("Signature: " + str(data.get("Signature", "Unavailable")))
                            lines.append("Signer: " + str(data.get("Signer", "Unavailable")))
                            lines.append("Publisher (file metadata): " + str(data.get("Publisher") or "Unavailable"))
                            if parent_node:
                                values = list(tree.item(parent_node, "values"))
                                values[3] = data.get("Publisher") or "N/A"
                                values[4] = data.get("Signature") or "N/A"
                                tree.item(parent_node, values=values)
                    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
                        lines.append(f"Signature lookup unavailable: {exc}")
                # Search scheduled tasks only if running on Windows.
                if os.name == "nt":
                    quoted = selected_path.replace("'", "''")
                    ps_script = ("Get-ScheduledTask | ForEach-Object { $t=$_; foreach($a in $t.Actions) { "
                                 f"if($a.Execute -and $a.Execute -ieq '{quoted}') {{ "
                                 "[PSCustomObject]@{Name=$t.TaskName;Path=$t.TaskPath;Arguments=$a.Arguments} } } } "
                                 "| ConvertTo-Json -Compress")
                    try:
                        result = subprocess.run(
                            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                            capture_output=True, text=True, timeout=12, creationflags=0x08000000)
                        if result.returncode == 0 and result.stdout.strip():
                            data = json.loads(result.stdout)
                            for task in (data if isinstance(data, list) else [data]):
                                lines.append("Matching task: " + str(task.get("Path", "")) +
                                             str(task.get("Name", "")) +
                                             " " + str(task.get("Arguments", "") or ""))
                        else:
                            lines.append("Matching tasks: none found or unavailable.")
                    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
                        lines.append(f"Scheduled task lookup unavailable: {exc}")
        info.insert("end", "\n".join(lines))
        info.configure(state="disabled")

    def save_global_notification(self) -> None:
        self.store.set_setting("global_notify", "1" if self.global_notify.get() else "0")

    def save_hide_services(self) -> None:
        self.store.set_setting("hide_services", "1" if self.hide_services.get() else "0")
        self.redraw_table()

    def mark_service(self) -> None:
        # Classification only: never modifies Windows Services or systemd.
        self.set_category("Windows Service" if os.name == "nt" else "Pi Service")

    def mark_application(self) -> None:
        self.set_category("Application")

    def set_category(self, category: str) -> None:
        entry = self.selected()
        if entry:
            self.store.change_program(entry["identity"], "category", category)
            entry["category"] = category
            self.redraw_table()

    def selected(self) -> dict | None:
        choice = self.table.selection()
        return self.current.get(choice[0]) if choice else None

    def set_status(self, status: str) -> None:
        entry = self.selected()
        if entry:
            self.store.change_program(entry["identity"], "status", status)
            entry["status"] = status
            self.table.set(entry["rowid"], "status", status)

    def toggle_notify(self) -> None:
        entry = self.selected()
        if entry:
            enabled = not entry["notify"]
            self.store.change_program(entry["identity"], "notify", int(enabled))
            entry["notify"] = enabled
            self.table.set(entry["rowid"], "notify", "ON" if enabled else "OFF")

    def alert(self, key: str, message: str, details: dict, severity="Warning") -> None:
        now = time.monotonic()
        if now - self.last_alert.get(key, -1e9) < ALERT_COOLDOWN_SECONDS:
            return
        self.last_alert[key] = now
        self.store.add_event(severity, message, details)
        self.notice.set(f"{severity}: {message} — snapshot saved")
        if self.global_notify.get():
            try:
                from plyer import notification
                notification.notify(title="BloomCore Guardian", message=message,
                                    app_name="BloomCore Guardian", timeout=6)
            except (ImportError, OSError, Exception):
                # Never break monitoring because a desktop toast is unavailable.
                pass

    def sample(self) -> None:
        try:
            self._sample()
        except Exception as exc:
            self.notice.set(f"Collector error: {type(exc).__name__}: {exc}")
        finally:
            self.after(SAMPLE_MS, self.sample)

    def _sample(self) -> None:
        measurements = system_metrics()
        temp = measurements["temp_c"]
        temp_text = f"{temp:.1f}°C" if temp is not None else "N/A"
        self.stats.set(
            f"CPU {measurements['cpu']:.1f}%    RAM {measurements['ram_used_gb']:.2f} GB "
            f"({measurements['ram_percent']:.1f}%)    Disk {measurements['disk_percent']:.1f}%"
            f"    Temp {temp_text}    Uptime {int(measurements['uptime_sec']//3600)}h"
        )
        now = time.monotonic()
        new_current: dict[str, dict] = {}
        live_instances = set()
        recently_started = 0
        for proc in psutil.process_iter():
            info = safe_process_info(proc)
            if not info:
                continue
            unique = (info["pid"], info["created"])
            live_instances.add(unique)
            if self.previous_instances and unique not in self.previous_instances:
                recently_started += 1
            record = self.store.program(info)
            rowid = str(info["pid"]) + ":" + str(info["created"])
            entry = {**info, **record, "rowid": rowid,
                     "installed": get_install_date(info["exe"], self.install_dates) or "N/A"}
            new_current[rowid] = entry
        if self.previous_instances:
            self.process_starts.extend([now] * recently_started)
        self.previous_instances = live_instances
        self.process_starts = [t for t in self.process_starts if now - t <= BURST_WINDOW_SECONDS]
        if len(self.process_starts) >= BURST_THRESHOLD:
            self.alert("launch-burst", "Rapid process launch burst",
                       {"count": len(self.process_starts),
                        "window_sec": BURST_WINDOW_SECONDS, "metrics": measurements})
            self.process_starts.clear()
        if measurements["cpu"] >= CPU_ALERT_PERCENT:
            if self.cpu_high_since is None:
                self.cpu_high_since = now
            elif now - self.cpu_high_since >= CPU_ALERT_SECONDS:
                top = sorted(new_current.values(), key=lambda x: x["cpu"], reverse=True)[:10]
                self.alert("cpu-high", "Sustained high CPU usage",
                           {"metrics": measurements,
                            "top_processes": [
                                {"name": p["name"], "pid": p["pid"],
                                 "cpu": p["cpu"], "guardian_id": p["id"]}
                                for p in top]})
        else:
            self.cpu_high_since = None

        self.current = new_current
        self.redraw_table()

    def redraw_table(self) -> None:
        # Hide only user-marked rows; monitoring and history continue unchanged.
        selection = self.table.selection()
        selected_id = selection[0] if selection else None
        self.table.delete(*self.table.get_children())
        for entry in sorted(self.current.values(),
                            key=lambda x: (self.sort_value(x), x["id"], x["pid"]),
                            reverse=self.sort_desc):
            if self.hide_services.get() and entry["category"] in ("Windows Service", "Pi Service"):
                continue
            # Kernel pseudo-processes can report epoch timestamps, not actual starts.
            boot = psutil.boot_time()
            created = entry["created"]
            elapsed = max(0, time.time() - created) if created and created >= boot - 60 else None
            runtime_text = (f"{int(elapsed//3600)}h {int(elapsed%3600//60)}m"
                            if elapsed is not None and elapsed <= time.time() - boot + 60
                            else "N/A (system)")
            values = (entry["id"], entry["name"], entry["pid"], entry["status"],
                      entry["category"], "ON" if entry["notify"] else "OFF",
                      f"{entry['cpu']:.1f}%", f"{entry['memory']/1048576:.1f} MB",
                      entry["installed"], entry["first_seen"][:10],
                      datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M") if created >= boot - 60 else "N/A",
                      runtime_text,
                      entry["ppid"], entry["exe"] or "N/A")
            self.table.insert("", "end", iid=entry["rowid"], values=values)
        if selected_id in self.current and self.table.exists(selected_id):
            self.table.selection_set(selected_id)

    def view_events(self) -> None:
        window = tk.Toplevel(self)
        window.title("Guardian event history (local)")
        window.geometry("850x430")
        output = tk.Text(window, wrap="word")
        output.pack(fill="both", expand=True)
        rows = self.store.db.execute(
            "SELECT at,severity,label,details FROM events ORDER BY event_id DESC LIMIT 100"
        ).fetchall()
        for at, severity, label, details in rows:
            output.insert("end", f"{at}  [{severity}] {label}\n{details}\n\n")
        output.configure(state="disabled")


if __name__ == "__main__":
    Guardian().mainloop()
