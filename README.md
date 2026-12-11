# BLOOMCORE PROCESS GUARDIAN

Local-first, **read-only** process inventory and anomaly recorder for Windows and Raspberry Pi OS/Linux.

**Version:** 0.1.0 prototype. **Motto:** Observe → Record → Explain → Notify.

## Features implemented
- Live alphabetical process list with stable, persistent Guardian program IDs (`WIN-00001`, `PI-00001`) and current PIDs.
- User review statuses: Unknown / Review / Safe (labels only; not antivirus verdicts).
- Notifications ON/OFF saved per program, plus a global notification setting.
- CPU, RAM, disk, uptime and (where supported) Raspberry Pi temperature.
- Configurable CPU-spike and rapid-process-launch alerts, locally stored as JSON snapshots and SQLite history.
- Portable Python/Tkinter UI, read-only process inspection, optional desktop alerts.
- JSON event exports for inspection without allowing remote shell access.

## Run

Requires **Python 3.10+** and pip. From the repository folder:

```powershell
python -m pip install -r requirements.txt
python app.py
```

On Raspberry Pi OS, install Python Tk support if missing (`sudo apt install python3-tk`); use a virtual environment for pip packages if required by your distribution.

All user data stays in `~/.bloomcore-process-guardian/`.

## Safety and limitations
- Never kills processes, writes OS configuration, manages services, opens firewall ports, or downloads executables.
- A Safe label is a **user classification**; executable names can be spoofed. The initial ID is based on executable path, not independent malware verification.
- Polling cannot catch every short-lived process, including fast flashing command windows. Boot-time and short-lived event coverage require a future OS event collector (Windows Sysmon/4688, Linux audit/eBPF).
- Desktop notifications require the optional `plyer` package/platform integration; events are always saved locally.
- Temperature is a system sensor, not a per-process value.
- This is **not** antivirus or endpoint detection and response software. Keep your existing system protections enabled.

## Planned next
1. Boot/startup inventory for Task Scheduler, services, Windows Run keys, cron/systemd.
2. True process start/stop event collectors and a 30-second pre-event ring buffer.
3. User-configurable metrics/columns and GPU/network per-process telemetry when available.
4. Locally scoped read-only MCP tools, with redaction of sensitive commands and paths.
5. Test suite and packaging for Windows/Pi.
