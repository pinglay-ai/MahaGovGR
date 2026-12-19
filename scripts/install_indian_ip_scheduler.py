from __future__ import annotations

import argparse
import os
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
LABEL = "com.kotak.gbd.mahagovgr.daily"


def _resolve_python() -> str:
    venv_py = ROOT_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if venv_py.exists():
        return str(venv_py)
    return sys.executable


def _build_runner_command(python_bin: str) -> str:
    return (
        f'cd "{ROOT_DIR}" && APP_MODE=production "{python_bin}" processor.py '
        f'&& APP_MODE=production "{python_bin}" email_generator.py'
    )


def _macos_plist_bytes(python_bin: str, hour: int, minute: int) -> bytes:
    log_dir = ROOT_DIR / "data"
    log_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "Label": LABEL,
        "ProgramArguments": ["/bin/zsh", "-lc", _build_runner_command(python_bin)],
        "WorkingDirectory": str(ROOT_DIR),
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(log_dir / "scheduler.out.log"),
        "StandardErrorPath": str(log_dir / "scheduler.err.log"),
        "RunAtLoad": False,
    }
    return plistlib.dumps(payload)


def install_schedule(hour: int, minute: int, dry_run: bool) -> int:
    python_bin = _resolve_python()
    system = platform.system().lower()
    cmd_str = _build_runner_command(python_bin)

    if system == "darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        plist_bytes = _macos_plist_bytes(python_bin, hour, minute)
        if dry_run:
            print(f"[DRY-RUN] macOS launchd plist target: {plist_path}")
            print(plist_bytes.decode("utf-8"))
            return 0
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        plist_path.write_bytes(plist_bytes)
        subprocess.run(["launchctl", "unload", str(plist_path)], check=False, capture_output=True)
        subprocess.run(["launchctl", "load", str(plist_path)], check=True)
        print(f"Installed macOS launchd job {LABEL} at {hour:02d}:{minute:02d} local time ({plist_path}).")
        return 0

    if system == "linux":
        cron_line = f"{minute} {hour} * * * {cmd_str} >> \"{ROOT_DIR / 'data' / 'scheduler.out.log'}\" 2>&1 # {LABEL}"
        if dry_run:
            print("[DRY-RUN] Linux crontab entry:")
            print(cron_line)
            return 0
        existing = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=False)
        lines = [ln for ln in (existing.stdout or "").splitlines() if LABEL not in ln]
        lines.append(cron_line)
        subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)
        print(f"Installed Linux cron job ({LABEL}) at {hour:02d}:{minute:02d} local time.")
        return 0

    if system == "windows":
        task_cmd = f'cmd /c "{cmd_str}"'
        schtasks_args = [
            "schtasks",
            "/Create",
            "/F",
            "/SC",
            "DAILY",
            "/TN",
            LABEL,
            "/TR",
            task_cmd,
            "/ST",
            f"{hour:02d}:{minute:02d}",
        ]
        if dry_run:
            print("[DRY-RUN] Windows Task Scheduler command:")
            print(" ".join(schtasks_args))
            return 0
        subprocess.run(schtasks_args, check=True)
        print(f"Installed Windows Scheduled Task {LABEL} at {hour:02d}:{minute:02d} local time.")
        return 0

    print(f"Unsupported OS '{system}'. Run `{cmd_str}` via your system scheduler.", file=sys.stderr)
    return 1


def uninstall_schedule(dry_run: bool) -> int:
    system = platform.system().lower()
    if system == "darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        if dry_run:
            print(f"[DRY-RUN] Would unload and remove {plist_path}")
            return 0
        if plist_path.exists():
            subprocess.run(["launchctl", "unload", str(plist_path)], check=False)
            plist_path.unlink()
        print(f"Removed macOS launchd job {LABEL}.")
        return 0
    if system == "linux":
        if dry_run:
            print(f"[DRY-RUN] Would remove {LABEL} from crontab")
            return 0
        existing = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=False)
        lines = [ln for ln in (existing.stdout or "").splitlines() if LABEL not in ln]
        subprocess.run(["crontab", "-"], input="\n".join(lines) + ("\n" if lines else ""), text=True, check=True)
        print(f"Removed Linux cron job {LABEL}.")
        return 0
    if system == "windows":
        if dry_run:
            print(f"[DRY-RUN] Would delete Windows task {LABEL}")
            return 0
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", LABEL], check=False)
        print(f"Removed Windows Scheduled Task {LABEL}.")
        return 0
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Configure an Indian-IP workstation scheduler (08:00 AM IST) syncing directly to Turso Cloud."
    )
    parser.add_argument("--hour", type=int, default=8, help="Daily run hour in 24h local time (default: 8)")
    parser.add_argument("--minute", type=int, default=0, help="Daily run minute (default: 0)")
    parser.add_argument("--uninstall", action="store_true", help="Remove existing scheduled job")
    parser.add_argument("--dry-run", action="store_true", help="Print schedule config without modifying OS")
    args = parser.parse_args()

    if not (0 <= args.hour <= 23 and 0 <= args.minute <= 59):
        parser.error("--hour must be 0..23 and --minute must be 0..59.")

    if args.uninstall:
        return uninstall_schedule(dry_run=args.dry_run)
    return install_schedule(hour=args.hour, minute=args.minute, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
