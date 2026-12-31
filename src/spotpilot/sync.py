"""Sincronizare incrementala a istoricului Spotify si import Extended Streaming History."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import dashboard, library
from .client import SpotifyClient

TASK_NAME = "SpotpilotHistorySync"


def sync_recent_plays(client: SpotifyClient, *, limit: int = 50) -> dict[str, Any]:
    """Salveaza redarile recente in `~/.spotpilot/history.json` si raporteaza cate sunt noi."""
    path = dashboard._history_path()
    before = dashboard._load_json_file(path, [])
    before_count = len(before) if isinstance(before, list) else 0
    recent = library.recently_played(client, limit=limit)
    merged = dashboard.record_recent_plays(recent)
    return {
        "synced": True,
        "fetched": len(recent),
        "added": max(0, len(merged) - before_count),
        "total_history": len(merged),
        "newest": merged[0].get("played_at") if merged else None,
        "oldest": merged[-1].get("played_at") if merged else None,
        "history_path": str(path),
    }


def _normalize_export_row(row: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    # Format 1: Extended Streaming History (`ts`, `ms_played`, `master_metadata_*`)
    if "ts" in row and "ms_played" in row:
        name = row.get("master_metadata_track_name")
        artist = row.get("master_metadata_album_artist_name")
        ms = int(row.get("ms_played") or 0)
        if not name or ms < 10000:
            return None
        uri = str(row.get("spotify_track_uri") or "")
        tid = uri.split(":")[-1] if uri.startswith("spotify:track:") else None
        return {
            "played_at": str(row["ts"]),
            "id": tid,
            "name": str(name),
            "artists": [str(artist)] if artist else [],
            "artist_ids": [],
            "album": row.get("master_metadata_album_album_name"),
            "album_id": None,
            "cover_url": None,
            "duration_ms": ms,
            "uri": uri or None,
            "url": f"https://open.spotify.com/track/{tid}" if tid else None,
        }
    # Format 2: Account Data 1-year export (`endTime`, `msPlayed`, `trackName`, `artistName`)
    if "endTime" in row and "trackName" in row:
        ms = int(row.get("msPlayed") or 0)
        if ms < 10000:
            return None
        raw_et = str(row["endTime"]).strip()
        try:
            dt = datetime.strptime(raw_et, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            iso_ts = dt.isoformat().replace("+00:00", "Z")
        except ValueError:
            iso_ts = raw_et
        artist = row.get("artistName")
        return {
            "played_at": iso_ts,
            "id": None,
            "name": str(row["trackName"]),
            "artists": [str(artist)] if artist else [],
            "artist_ids": [],
            "album": None,
            "album_id": None,
            "cover_url": None,
            "duration_ms": ms,
            "uri": None,
            "url": None,
        }
    return None


def _iter_export_payloads(source: Path):
    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source, "r") as zf:
            for name in zf.namelist():
                if name.lower().endswith(".json") and ("streaming" in name.lower() or "history" in name.lower()):
                    try:
                        yield name, json.loads(zf.read(name).decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        continue
    elif source.is_file() and source.suffix.lower() == ".json":
        yield source.name, json.loads(source.read_text(encoding="utf-8"))
    elif source.is_dir():
        for p in sorted(source.rglob("*.json")):
            if "streaming" in p.name.lower() or "history" in p.name.lower():
                try:
                    yield p.name, json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
    else:
        raise ValueError(f"Cale invalida pentru import: {source}")


def import_streaming_history(source_path: str) -> dict[str, Any]:
    """Importa arhiva ZIP, folderul sau fisierele JSON de la Spotify in `history.json`."""
    source = Path(source_path).expanduser().resolve()
    if not source.exists():
        raise ValueError(f"Fisierul/folderul nu exista: {source}")

    parsed_rows: list[dict[str, Any]] = []
    files_read: list[str] = []
    for fname, data in _iter_export_payloads(source):
        if not isinstance(data, list):
            continue
        files_read.append(fname)
        for row in data:
            norm = _normalize_export_row(row)
            if norm is not None:
                parsed_rows.append(norm)

    path = dashboard._history_path()
    before = dashboard._load_json_file(path, [])
    before_count = len(before) if isinstance(before, list) else 0
    merged = dashboard.record_recent_plays(parsed_rows)
    return {
        "imported": True,
        "files_read": len(files_read),
        "parsed_plays": len(parsed_rows),
        "added": max(0, len(merged) - before_count),
        "total_history": len(merged),
        "newest": merged[0].get("played_at") if merged else None,
        "oldest": merged[-1].get("played_at") if merged else None,
        "history_path": str(path),
    }


def _sync_pythonw() -> str:
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    return str(pyw) if pyw.is_file() else str(py)


def install_sync_task(*, interval_minutes: int = 30, task_name: str = TASK_NAME) -> dict[str, Any]:
    """Inregistreaza un task Windows Task Scheduler care ruleaza `spotpilot sync` silently."""
    if os.name != "nt":
        raise RuntimeError(
            "Instalarea automata e disponibila doar pe Windows. Pe Linux/macOS adauga in cron: "
            f"*/{interval_minutes} * * * * spotpilot sync"
        )
    mins = min(max(5, int(interval_minutes)), 1440)
    cmd_str = f'"{_sync_pythonw()}" -m spotpilot.cli sync'
    proc = subprocess.run(
        ["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", str(mins), "/TN", task_name, "/TR", cmd_str],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "schtasks failed").strip())
    return {"installed": True, "task_name": task_name, "interval_minutes": mins, "command": cmd_str}


def uninstall_sync_task(*, task_name: str = TASK_NAME) -> dict[str, Any]:
    if os.name != "nt":
        return {"removed": False, "reason": "unsupported_os"}
    proc = subprocess.run(
        ["schtasks", "/Delete", "/F", "/TN", task_name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {
        "removed": proc.returncode == 0,
        "task_name": task_name,
        "detail": (proc.stdout or proc.stderr).strip(),
    }


def sync_task_status(*, task_name: str = TASK_NAME) -> dict[str, Any]:
    if os.name != "nt":
        return {"installed": False, "reason": "unsupported_os"}
    proc = subprocess.run(
        ["schtasks", "/Query", "/TN", task_name, "/FO", "LIST"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {
        "installed": proc.returncode == 0,
        "task_name": task_name,
        "detail": (proc.stdout or proc.stderr).strip()[:500],
    }
