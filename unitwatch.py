#!/usr/bin/env python3
"""unitwatch - systemd Crash Watchdog with journalctl logs & Discord/Telegram alerts."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def get_system_metrics() -> dict[str, str]:
    # RAM from /proc/meminfo
    mem_str = "n/a"
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        data = {}
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                data[parts[0].rstrip(":")] = int(parts[1])
        total = data.get("MemTotal", 0)
        avail = data.get("MemAvailable", 0)
        if total > 0:
            used_pct = round(((total - avail) / total) * 100, 1)
            mem_str = f"{round((total - avail)/1024)} / {round(total/1024)} MiB ({used_pct}%)"

    # Disk usage
    du = shutil.disk_usage("/")
    disk_pct = round((du.used / du.total) * 100, 1)
    disk_str = f"{round(du.used / (1024**3), 1)} / {round(du.total / (1024**3), 1)} GiB ({disk_pct}%)"

    # Load average
    try:
        load = ", ".join(f"{x:.2f}" for x in os.getloadavg())
    except OSError:
        load = "n/a"

    return {"ram": mem_str, "disk": disk_str, "load": load, "host": socket.gethostname()}


def get_unit_state(unit: str) -> dict[str, str]:
    res = subprocess.run(
        ["systemctl", "show", unit, "--property=ActiveState,SubState,Result"],
        capture_output=True,
        text=True,
        check=False,
    )
    props = {"ActiveState": "unknown", "SubState": "unknown", "Result": "unknown"}
    for line in res.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()
    return props


def get_journal_tail(unit: str, lines: int = 15) -> str:
    res = subprocess.run(
        ["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"],
        capture_output=True,
        text=True,
        check=False,
    )
    out = (res.stdout or res.stderr or "").strip()
    return out[-1500:] if out else "(keine Logs verfügbar)"


def send_discord(webhook_url: str, unit: str, state: dict, metrics: dict, logs: str, recovered: bool = False) -> None:
    if not webhook_url or "DEINE_ID" in webhook_url:
        return
    title = f"RECOVERED: {unit} ({metrics['host']})" if recovered else f"SERVICE DOWN: {unit} ({metrics['host']})"
    color = 0x22C55E if recovered else 0xEF4444

    fields = [
        {"name": "Status", "value": f"`{state['ActiveState']} ({state['SubState']})` / `{state['Result']}`", "inline": True},
        {"name": "RAM", "value": metrics["ram"], "inline": True},
        {"name": "Disk (/)", "value": metrics["disk"], "inline": True},
        {"name": "Load", "value": metrics["load"], "inline": True},
    ]
    desc = "" if recovered else f"**Letzte Log-Zeilen (`journalctl`):**\n```\n{logs}\n```"
    payload = {
        "embeds": [
            {
                "title": title,
                "description": desc[:4000],
                "color": color,
                "fields": fields,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "footer": {"text": "unitwatch"},
            }
        ]
    }
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "unitwatch/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8):
        pass


def send_telegram(bot_token: str, chat_id: str, unit: str, state: dict, metrics: dict, logs: str, recovered: bool = False) -> None:
    if not bot_token or not chat_id:
        return
    status_label = "RECOVERED" if recovered else "SERVICE DOWN"
    text = (
        f"[{status_label}] {unit} @ {metrics['host']}\n"
        f"State: {state['ActiveState']} ({state['SubState']})\n"
        f"RAM: {metrics['ram']} | Disk: {metrics['disk']} | Load: {metrics['load']}"
    )
    if not recovered:
        text += f"\n\nLogs:\n{logs[:2500]}"

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    req = urllib.request.Request(
        url,
        data=json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8):
        pass


def alert_all(cfg: dict, unit: str, state: dict, recovered: bool = False) -> None:
    metrics = get_system_metrics()
    logs = "" if recovered else get_journal_tail(unit, lines=int(cfg.get("log_lines", 15)))
    webhook = os.getenv("DISCORD_WEBHOOK_URL") or cfg.get("discord_webhook_url", "")
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN") or cfg.get("telegram_bot_token", "")
    tg_chat = os.getenv("TELEGRAM_CHAT_ID") or cfg.get("telegram_chat_id", "")

    if webhook:
        send_discord(webhook, unit, state, metrics, logs, recovered=recovered)
    if tg_token and tg_chat:
        send_telegram(tg_token, tg_chat, unit, state, metrics, logs, recovered=recovered)


def main() -> int:
    parser = argparse.ArgumentParser(description="unitwatch: systemd Crash Watchdog")
    parser.add_argument("--config", default="/etc/unitwatch/config.json", help="Pfad zur Config")
    parser.add_argument("--unit", help="Einzelnen ausgefallenen Dienst sofort melden (z. B. via systemd OnFailure=)")
    parser.add_argument("--once", action="store_true", help="Alle Units einmalig prüfen und beenden")
    args = parser.parse_args()

    cfg = {
        "interval_seconds": 30,
        "log_lines": 15,
        "units": [],
        "discord_webhook_url": "",
        "telegram_bot_token": "",
        "telegram_chat_id": "",
    }
    if Path(args.config).exists():
        cfg.update(json.loads(Path(args.config).read_text(encoding="utf-8")))

    if args.unit:
        state = get_unit_state(args.unit)
        alert_all(cfg, args.unit, state, recovered=(state["ActiveState"] == "active"))
        return 0

    units = cfg.get("units", [])
    if not units:
        print("Keine Units in der Config angegeben.", file=sys.stderr)
        return 1

    last_active: dict[str, bool] = {}
    interval = int(cfg.get("interval_seconds", 30))

    while True:
        for unit in units:
            state = get_unit_state(unit)
            is_active = state["ActiveState"] == "active"
            prev = last_active.get(unit)
            last_active[unit] = is_active

            if (prev is None and not is_active) or (prev is True and not is_active):
                print(f"[ALERT] {unit} is {state['ActiveState']} ({state['SubState']})")
                alert_all(cfg, unit, state, recovered=False)
            elif prev is False and is_active:
                print(f"[RECOVERED] {unit} is active again")
                alert_all(cfg, unit, state, recovered=True)

        if args.once:
            break
        time.sleep(interval)

    return 0


if __name__ == "__main__":
    sys.exit(main())
