"""Motor de statistici si dashboard dinamic SpotPilot (date live din Spotify API).

Combina:
1. Istoric local incremental (`~/.spotpilot/history.json`) alimentat din `GET /me/player/recently-played`,
   pentru minute reale ascultate si comparatii intre perioade fara a inventa cifre.
2. Top piese si top artisti din Spotify (`short_term`, `medium_term`, `long_term`), plus playlisturi.
3. Imbogatire automata a genurilor (cand Spotify Development Mode omite `genres`) via iTunes
   Artist Search API, cu cache local (`~/.spotpilot/genre_cache.json`).
4. Randare HTML5 + SVG interactiva si autonoma (fara CDN extern), adaptata dinamic cerintelor
   utilizatorului (perioada, sectiuni, top N, tema de culoare, filtru playlist).
"""

from __future__ import annotations

import html as html_lib
import json
import math
import os
import webbrowser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from . import library
from .client import SpotifyClient
from .config import config_dir

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
USER_AGENT = "Spotpilot/0.1.0 (https://github.com/FiredMosquito831/Spotpilot)"

PERIOD_MAP = {
    "recent": ("recent", "Ultimele redări"),
    "week": ("recent", "Săptămâna ta"),
    "7d": ("recent", "Ultimele 7 zile"),
    "4_weeks": ("short_term", "Ultimele 4 săptămâni"),
    "short_term": ("short_term", "Ultimele 4 săptămâni"),
    "month": ("short_term", "Ultima lună"),
    "6_months": ("medium_term", "Ultimele 6 luni"),
    "medium_term": ("medium_term", "Ultimele 6 luni"),
    "all_time": ("long_term", "Din totdeauna"),
    "long_term": ("long_term", "Din totdeauna"),
}

THEME_PALETTES = {
    "violet": {"accent": "#8b5cf6", "accent_dark": "#6d28d9", "glow": "rgba(139, 92, 246, 0.28)"},
    "emerald": {"accent": "#10b981", "accent_dark": "#047857", "glow": "rgba(16, 185, 129, 0.25)"},
    "crimson": {"accent": "#ef4444", "accent_dark": "#b91c1c", "glow": "rgba(239, 68, 68, 0.25)"},
    "amber": {"accent": "#f59e0b", "accent_dark": "#b45309", "glow": "rgba(245, 158, 11, 0.25)"},
}

DONUT_COLORS = ["#7c3aed", "#2563eb", "#10b981", "#f59e0b", "#ec4899", "#06b6d4", "#a855f7"]


def _history_path() -> Path:
    return config_dir() / "history.json"


def _genre_cache_path() -> Path:
    return config_dir() / "genre_cache.json"


def _dashboards_dir() -> Path:
    return config_dir() / "dashboards"


def _load_json_file(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save_json_file(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def record_recent_plays(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adauga redarile recente in `~/.spotpilot/history.json`, deduplicate dupa `played_at`."""
    path = _history_path()
    existing = _load_json_file(path, [])
    if not isinstance(existing, list):
        existing = []

    by_ts: dict[str, dict[str, Any]] = {}
    for row in existing:
        if isinstance(row, dict) and row.get("played_at"):
            by_ts[str(row["played_at"])] = row

    changed = False
    for tr in items:
        ts = str(tr.get("played_at") or "").strip()
        if not ts:
            continue
        if ts not in by_ts:
            by_ts[ts] = {
                "played_at": ts,
                "id": tr.get("id"),
                "name": tr.get("name"),
                "artists": tr.get("artists") or [],
                "artist_ids": tr.get("artist_ids") or [],
                "album": tr.get("album"),
                "album_id": tr.get("album_id"),
                "cover_url": tr.get("cover_url"),
                "duration_ms": tr.get("duration_ms") or 0,
                "uri": tr.get("uri"),
                "url": tr.get("url"),
            }
            changed = True

    merged = sorted(by_ts.values(), key=lambda x: str(x.get("played_at") or ""), reverse=True)[:5000]
    if changed:
        _save_json_file(path, merged)
    return merged


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _lookup_itunes_artist_genre(artist_name: str, endpoint: str, timeout: float = 5.0) -> str | None:
    try:
        resp = httpx.get(
            endpoint,
            params={"term": artist_name, "entity": "musicArtist", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code >= 400:
            return None
        results = resp.json().get("results") or []
        if results and results[0].get("primaryGenreName"):
            return str(results[0]["primaryGenreName"]).strip()
    except Exception:
        return None
    return None


def enrich_artist_genres(artists: list[dict[str, Any]], *, max_lookup: int = 15) -> dict[str, list[str]]:
    """Returneaza mapare `artist_name -> [genuri]`, folosind Spotify si fallback iTunes cu cache."""
    cache_path = _genre_cache_path()
    cache = _load_json_file(cache_path, {})
    if not isinstance(cache, dict):
        cache = {}

    now = datetime.now(timezone.utc).timestamp()
    ttl = 7 * 86400
    result: dict[str, list[str]] = {}
    to_fetch: list[str] = []

    for a in artists[:max_lookup]:
        name = str(a.get("name") or "").strip()
        if not name:
            continue
        sp_genres = [str(g).strip() for g in (a.get("genres") or []) if str(g).strip()]
        if sp_genres:
            result[name] = sp_genres
            continue
        key = name.lower()
        cached = cache.get(key)
        if isinstance(cached, dict) and (now - float(cached.get("ts") or 0)) < ttl and cached.get("genres"):
            result[name] = list(cached["genres"])
        else:
            to_fetch.append(name)

    if to_fetch:
        endpoint = os.environ.get("SPOTPILOT_ITUNES_URL", ITUNES_SEARCH_URL).strip()
        with ThreadPoolExecutor(max_workers=min(6, len(to_fetch))) as pool:
            futs = {name: pool.submit(_lookup_itunes_artist_genre, name, endpoint) for name in to_fetch}
            cache_dirty = False
            for name, fut in futs.items():
                genre = fut.result()
                if genre:
                    result[name] = [genre]
                    cache[name.lower()] = {"genres": [genre], "ts": now}
                    cache_dirty = True
            if cache_dirty:
                _save_json_file(cache_path, cache)

    return result


def _normalize_period(period: str) -> tuple[str, str]:
    key = (period or "recent").strip().lower().replace(" ", "_")
    return PERIOD_MAP.get(key, ("recent", "Ultimele redări"))


def _format_date_range_ro(start: datetime | None, end: datetime | None) -> str:
    months = ["IAN", "FEB", "MAR", "APR", "MAI", "IUN", "IUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
    if not start or not end:
        now = datetime.now()
        return f"{now.day} {months[now.month - 1]} {now.year}"
    s_local = start.astimezone()
    e_local = end.astimezone()
    if s_local.year == e_local.year and s_local.month == e_local.month:
        if s_local.day == e_local.day:
            return f"{e_local.day} {months[e_local.month - 1]} {e_local.year}"
        return f"{s_local.day}–{e_local.day} {months[e_local.month - 1]} {e_local.year}"
    return f"{s_local.day} {months[s_local.month - 1]} – {e_local.day} {months[e_local.month - 1]} {e_local.year}"


def _aggregate_albums_from_tracks(
    tracks: list[dict[str, Any]],
    *,
    weighted: bool = False,
    top_n: int = 5,
) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    total = len(tracks)
    for idx, tr in enumerate(tracks):
        alb_name = str(tr.get("album") or "").strip()
        if not alb_name:
            continue
        alb_id = str(tr.get("album_id") or "").strip()
        key = alb_id or f"{alb_name.lower()}::{','.join(tr.get('artists') or []).lower()}"
        weight = (total - idx) if weighted else 1
        dur_ms = int(tr.get("duration_ms") or 0)
        entry = buckets.setdefault(
            key,
            {
                "id": alb_id or None,
                "name": alb_name,
                "artists": tr.get("artists") or [],
                "cover_url": tr.get("cover_url"),
                "url": f"https://open.spotify.com/album/{alb_id}" if alb_id else tr.get("url"),
                "uri": f"spotify:album:{alb_id}" if alb_id else tr.get("uri"),
                "plays": 0,
                "minutes": 0.0,
                "score": 0,
            },
        )
        entry["plays"] += 1
        entry["minutes"] += dur_ms / 60000.0
        entry["score"] += weight
        if not entry["cover_url"] and tr.get("cover_url"):
            entry["cover_url"] = tr.get("cover_url")

    ranked = sorted(buckets.values(), key=lambda x: (x["score"], x["plays"], x["minutes"]), reverse=True)
    for r in ranked:
        r["minutes"] = round(r["minutes"], 1)
    return ranked[:top_n]


def _aggregate_genres(
    artists: list[dict[str, Any]],
    artist_genres: dict[str, list[str]],
    *,
    top_n: int = 5,
) -> list[dict[str, Any]]:
    weights: Counter[str] = Counter()
    total = len(artists)
    for idx, a in enumerate(artists):
        name = str(a.get("name") or "").strip()
        genres = artist_genres.get(name) or [str(g) for g in (a.get("genres") or [])]
        w = max(1, total - idx)
        for g_idx, g in enumerate(genres[:3]):
            clean = str(g).strip()
            if clean:
                weights[clean] += w * (3 - g_idx)

    if not weights:
        return []

    top = weights.most_common(top_n)
    total_w = sum(val for _, val in top) or 1
    out: list[dict[str, Any]] = []
    running_pct = 0
    for i, (g_name, val) in enumerate(top):
        if i == len(top) - 1:
            pct = max(1, 100 - running_pct)
        else:
            pct = max(1, round(val * 100 / total_w))
            running_pct += pct
        out.append({
            "name": g_name.title() if g_name.islower() else g_name,
            "percent": pct,
            "color": DONUT_COLORS[i % len(DONUT_COLORS)],
        })
    return out


def _build_daily_minutes(
    plays: list[dict[str, Any]],
    start_d: datetime | None,
    end_d: datetime | None,
) -> list[dict[str, Any]]:
    ro_days = ["Lun", "Mar", "Mie", "Joi", "Vin", "Sâm", "Dum"]
    by_day_min: defaultdict[str, float] = defaultdict(float)
    by_day_plays: Counter[str] = Counter()
    dates_seen: list[datetime] = []

    for p in plays:
        dt = _parse_iso(p.get("played_at"))
        if not dt:
            continue
        loc = dt.astimezone()
        dkey = loc.strftime("%Y-%m-%d")
        by_day_min[dkey] += int(p.get("duration_ms") or 0) / 60000.0
        by_day_plays[dkey] += 1
        dates_seen.append(loc)

    if start_d is None and dates_seen:
        start_d = min(dates_seen)
    if end_d is None and dates_seen:
        end_d = max(dates_seen)
    if start_d is None or end_d is None:
        return []

    s_date = start_d.date()
    e_date = end_d.date()
    if e_date < s_date:
        s_date, e_date = e_date, s_date

    # Limitam la cel mult 14 zile pentru claritatea barelor
    if (e_date - s_date).days > 13:
        s_date = e_date - timedelta(days=6)

    out: list[dict[str, Any]] = []
    cur = s_date
    while cur <= e_date:
        key = cur.strftime("%Y-%m-%d")
        out.append({
            "date": key,
            "day_short": ro_days[cur.weekday()],
            "day_num": str(cur.day),
            "minutes": round(by_day_min[key], 1),
            "plays": by_day_plays[key],
        })
        cur += timedelta(days=1)
    return out


def _parse_iso_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.strptime(value.strip(), "%Y-%m-%d")
        return dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    except ValueError as exc:
        raise ValueError(f"Data invalida '{value}'. Foloseste formatul YYYY-MM-DD.") from exc


def build_dashboard_data(
    client: SpotifyClient,
    *,
    period: str = "recent",
    start_date: str | None = None,
    end_date: str | None = None,
    title: str | None = None,
    accent_title: str | None = None,
    subtitle: str | None = None,
    primary_list: str = "albums",
    spotlight_type: str = "track",
    chart_style: str = "donut",
    top_n: int = 5,
    theme: str = "violet",
    playlist_id: str | None = None,
    artist_filter: str | None = None,
    show_genres: bool = True,
    show_spotlight: bool = True,
    show_daily_chart: bool = False,
    show_user_footer: bool = True,
) -> dict[str, Any]:
    """Colecteaza date reale din Spotify API si construieste payload-ul complet de dashboard."""
    mode, period_label = _normalize_period(period)
    cap_n = min(max(3, top_n), 10)
    chosen_list = primary_list.strip().lower()
    if chosen_list not in ("albums", "artists", "tracks", "playlists"):
        raise ValueError("primary_list trebuie sa fie 'albums', 'artists', 'tracks' sau 'playlists'.")
    if spotlight_type not in ("track", "artist", "album"):
        raise ValueError("spotlight_type trebuie sa fie 'track', 'artist' sau 'album'.")
    chosen_chart = chart_style.strip().lower()
    if chosen_chart not in ("donut", "pie"):
        raise ValueError("chart_style trebuie sa fie 'donut' sau 'pie'.")

    start_dt = _parse_iso_date(start_date)
    end_dt = _parse_iso_date(end_date)
    has_custom_range = bool(start_dt or end_dt)
    if has_custom_range:
        mode = "recent"
        period_label = "Săptămâna ta" if (start_dt and end_dt and (end_dt.date() - start_dt.date()).days == 6) else "Interval personalizat"

    with ThreadPoolExecutor(max_workers=5) as pool:
        f_me = pool.submit(library.whoami, client)
        f_recent = pool.submit(library.recently_played, client, limit=50)
        tr_range = "short_term" if mode == "recent" else mode
        f_top_tracks = pool.submit(library.top_items, client, item_type="tracks", time_range=tr_range, limit=50)
        f_top_artists = pool.submit(library.top_items, client, item_type="artists", time_range=tr_range, limit=30)
        f_playlists = (
            pool.submit(library.list_playlists, client, max_items=30)
            if chosen_list == "playlists"
            else None
        )
        f_playlist_detail = (
            pool.submit(library.get_playlist, client, playlist_id, include_items=True, max_items=200)
            if playlist_id
            else None
        )

        me = f_me.result()
        recent_raw = f_recent.result()
        top_tracks_raw = f_top_tracks.result()
        top_artists_raw = f_top_artists.result()
        playlists_raw = f_playlists.result() if f_playlists else []
        playlist_detail = f_playlist_detail.result() if f_playlist_detail else None

    history = record_recent_plays(recent_raw)

    # Filtru optional (playlist sau artist)
    active_tracks = list(playlist_detail["items"]) if playlist_detail else list(top_tracks_raw)
    if artist_filter:
        needle = artist_filter.strip().lower()
        active_tracks = [
            t for t in active_tracks if any(needle in a.lower() for a in (t.get("artists") or []))
        ]
        recent_filtered = [
            t for t in recent_raw if any(needle in a.lower() for a in (t.get("artists") or []))
        ]
        history_filtered = [
            t for t in history if any(needle in a.lower() for a in (t.get("artists") or []))
        ]
    else:
        recent_filtered = recent_raw
        history_filtered = history

    # Calcul minute reale din istoricul disponibil
    now = datetime.now(timezone.utc)
    daily_minutes: list[dict[str, Any]] = []
    if has_custom_range:
        s_str = start_dt.strftime("%Y-%m-%d") if start_dt else "0000-01-01"
        e_str = end_dt.strftime("%Y-%m-%d") if end_dt else "9999-12-31"
        cur_plays = []
        for p in history_filtered:
            dt = _parse_iso(p.get("played_at"))
            if dt is not None:
                dkey = dt.astimezone().strftime("%Y-%m-%d")
                if s_str <= dkey <= e_str:
                    cur_plays.append(p)
        daily_minutes = _build_daily_minutes(cur_plays, start_dt, end_dt)
        date_range_label = _format_date_range_ro(start_dt, end_dt)
        total_minutes = round(sum(int(p.get("duration_ms") or 0) for p in cur_plays) / 60000.0)
        delta_pct = None
        play_count = len(cur_plays)
        timestamps = [dt for dt in (_parse_iso(p.get("played_at")) for p in cur_plays) if dt is not None]
        if timestamps and start_dt and min(timestamps).astimezone().date() > start_dt.date():
            first_loc = min(timestamps).astimezone()
            months_l = ["ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sep", "oct", "nov", "dec"]
            minutes_note = f"{play_count} redări (din {first_loc.day} {months_l[first_loc.month - 1]})"
        else:
            minutes_note = f"din {play_count} redări reale"
        source_tracks_for_recent = cur_plays
    elif mode == "recent":
        week_ago = now - timedelta(days=7)
        two_weeks_ago = now - timedelta(days=14)
        cur_plays = [
            p for p in history_filtered
            if (_parse_iso(p.get("played_at")) or now) >= week_ago
        ]
        if len(cur_plays) < len(recent_filtered):
            # Daca ultimele 50 redari depasesc 7 zile, pastram tot esantionul recent ca fallback clar etichetat
            cur_plays = cur_plays or recent_filtered
        prev_plays = [
            p for p in history_filtered
            if two_weeks_ago <= (_parse_iso(p.get("played_at")) or datetime.min.replace(tzinfo=timezone.utc)) < week_ago
        ]
        timestamps = [dt for dt in (_parse_iso(p.get("played_at")) for p in cur_plays) if dt is not None]
        daily_minutes = _build_daily_minutes(cur_plays, None, None)
        date_range_label = _format_date_range_ro(min(timestamps) if timestamps else None, max(timestamps) if timestamps else None)
        total_minutes = round(sum(int(p.get("duration_ms") or 0) for p in cur_plays) / 60000.0)
        prev_minutes = round(sum(int(p.get("duration_ms") or 0) for p in prev_plays) / 60000.0)
        delta_pct = (
            round(((total_minutes - prev_minutes) / prev_minutes) * 100)
            if prev_minutes > 0
            else None
        )
        play_count = len(cur_plays)
        minutes_note = f"din {play_count} redări recente"
        source_tracks_for_recent = cur_plays
    else:
        cur_plays = history_filtered if history_filtered else recent_filtered
        daily_minutes = _build_daily_minutes(cur_plays, None, None)
        total_minutes = round(sum(int(t.get("duration_ms") or 0) for t in active_tracks) / 60000.0)
        delta_pct = None
        play_count = len(active_tracks)
        date_range_label = period_label.upper()
        minutes_note = f"durată cumulată a celor {play_count} piese top ({period_label})"
        source_tracks_for_recent = active_tracks

    # Top liste
    if mode == "recent" and not playlist_id:
        top_albums = _aggregate_albums_from_tracks(source_tracks_for_recent, weighted=False, top_n=cap_n)
        if len(top_albums) < cap_n:
            extra = _aggregate_albums_from_tracks(active_tracks, weighted=True, top_n=cap_n)
            seen_alb = {a["name"].lower() for a in top_albums}
            for e in extra:
                if e["name"].lower() not in seen_alb:
                    top_albums.append(e)
                    seen_alb.add(e["name"].lower())
                if len(top_albums) >= cap_n:
                    break
    else:
        top_albums = _aggregate_albums_from_tracks(active_tracks, weighted=True, top_n=cap_n)

    # Top piese (cu numar real de redari in history/recent)
    play_counter: Counter[str] = Counter()
    for p in (cur_plays if mode == "recent" else history_filtered):
        tid = str(p.get("id") or p.get("name") or "")
        if tid:
            play_counter[tid] += 1

    top_tracks_out: list[dict[str, Any]] = []
    if mode == "recent" and not playlist_id and cur_plays:
        by_tid: dict[str, dict[str, Any]] = {}
        for p in cur_plays:
            tid = str(p.get("id") or p.get("name") or "")
            if not tid:
                continue
            item = by_tid.setdefault(tid, {
                "id": p.get("id"),
                "name": p.get("name"),
                "artists": p.get("artists") or [],
                "album": p.get("album"),
                "cover_url": p.get("cover_url"),
                "duration_ms": p.get("duration_ms") or 0,
                "url": p.get("url"),
                "uri": p.get("uri"),
                "plays": 0,
            })
            item["plays"] += 1
        top_tracks_out = sorted(by_tid.values(), key=lambda x: x["plays"], reverse=True)[:cap_n]
        # Daca toate au 1 play, completam cu ordinea din top_tracks_raw pentru relevanta
        if top_tracks_out and top_tracks_out[0]["plays"] == 1 and top_tracks_raw:
            top_tracks_out = [
                {
                    "id": t.get("id"),
                    "name": t.get("name"),
                    "artists": t.get("artists") or [],
                    "album": t.get("album"),
                    "cover_url": t.get("cover_url"),
                    "duration_ms": t.get("duration_ms") or 0,
                    "url": t.get("url"),
                    "uri": t.get("uri"),
                    "plays": play_counter.get(str(t.get("id") or ""), 0),
                }
                for t in active_tracks[:cap_n]
            ]
    else:
        top_tracks_out = [
            {
                "id": t.get("id"),
                "name": t.get("name"),
                "artists": t.get("artists") or [],
                "album": t.get("album"),
                "cover_url": t.get("cover_url"),
                "duration_ms": t.get("duration_ms") or 0,
                "url": t.get("url"),
                "uri": t.get("uri"),
                "plays": play_counter.get(str(t.get("id") or ""), 0),
            }
            for t in active_tracks[:cap_n]
        ]

    # Top artisti (+ cover fallback din albume/piese pentru avatar vizual cand Spotify omite imaginea)
    artist_covers: dict[str, str] = {}
    for t in [*top_tracks_raw, *recent_raw]:
        if t.get("cover_url"):
            for a_name in (t.get("artists") or []):
                artist_covers.setdefault(a_name.lower(), str(t["cover_url"]))

    if artist_filter:
        needle = artist_filter.strip().lower()
        filtered_artists = [a for a in top_artists_raw if needle in str(a.get("name") or "").lower()]
    else:
        filtered_artists = top_artists_raw

    top_artists_out = [
        {
            "id": a.get("id"),
            "name": a.get("name"),
            "url": a.get("url"),
            "uri": a.get("uri"),
            "genres": a.get("genres") or [],
            "cover_url": artist_covers.get(str(a.get("name") or "").lower()),
        }
        for a in filtered_artists[:cap_n]
    ]

    # Genuri (din Spotify sau iTunes fallback)
    genres_out: list[dict[str, Any]] = []
    if show_genres:
        if has_custom_range and cur_plays:
            # Pentru un interval de date exact, ponderam genurile dupa minutele reale ascultate per artist
            artist_minutes: Counter[str] = Counter()
            for p in cur_plays:
                dur_min = max(0.2, int(p.get("duration_ms") or 0) / 60000.0)
                for a_name in (p.get("artists") or [])[:2]:
                    clean_a = str(a_name).strip()
                    if clean_a:
                        artist_minutes[clean_a] += dur_min
            ranked_artists = [name for name, _ in artist_minutes.most_common(25)]
            genre_source_artists = [{"name": name, "genres": []} for name in ranked_artists]
            artist_genres_map = enrich_artist_genres(genre_source_artists, max_lookup=25)
            g_weights: Counter[str] = Counter()
            for name, mins_val in artist_minutes.most_common(25):
                gs = artist_genres_map.get(name) or []
                if gs:
                    g_weights[gs[0]] += mins_val
            if g_weights:
                top_g = g_weights.most_common(min(cap_n, 6))
                total_gw = sum(v for _, v in top_g) or 1.0
                running_pct = 0
                for i, (g_name, val) in enumerate(top_g):
                    if i == len(top_g) - 1:
                        pct = max(1, 100 - running_pct)
                    else:
                        pct = max(1, round(val * 100.0 / total_gw))
                        running_pct += pct
                    genres_out.append({
                        "name": g_name.title() if g_name.islower() else g_name,
                        "percent": pct,
                        "color": DONUT_COLORS[i % len(DONUT_COLORS)],
                    })
        else:
            genre_source_artists = filtered_artists[:15]
            if not genre_source_artists and active_tracks:
                seen_a: set[str] = set()
                genre_source_artists = []
                for t in active_tracks:
                    for a_name in (t.get("artists") or []):
                        if a_name.lower() not in seen_a:
                            seen_a.add(a_name.lower())
                            genre_source_artists.append({"name": a_name, "genres": []})
            artist_genres_map = enrich_artist_genres(genre_source_artists, max_lookup=15)
            genres_out = _aggregate_genres(genre_source_artists, artist_genres_map, top_n=min(cap_n, 6))

    # Lista principala selectata dinamic
    if chosen_list == "albums":
        primary_title = f"Top {cap_n} albume ascultate"
        primary_items = [
            {
                "rank": i + 1,
                "title": a["name"],
                "subtitle": ", ".join(a["artists"]),
                "meta": f"{a['plays']} piese · {a['minutes']} min" if a["plays"] > 1 else f"{a['minutes']} min",
                "cover_url": a.get("cover_url"),
                "url": a.get("url"),
            }
            for i, a in enumerate(top_albums)
        ]
    elif chosen_list == "artists":
        primary_title = f"Top {cap_n} artiști ascultați"
        primary_items = [
            {
                "rank": i + 1,
                "title": a["name"],
                "subtitle": ", ".join(a["genres"][:2]) if a.get("genres") else "Spotify Artist",
                "meta": "",
                "cover_url": a.get("cover_url"),
                "url": a.get("url"),
            }
            for i, a in enumerate(top_artists_out)
        ]
    elif chosen_list == "tracks":
        primary_title = f"Top {cap_n} piese ascultate"
        primary_items = [
            {
                "rank": i + 1,
                "title": t["name"],
                "subtitle": ", ".join(t["artists"]),
                "meta": f"{t['plays']} ascultări" if t["plays"] > 0 else "",
                "cover_url": t.get("cover_url"),
                "url": t.get("url"),
            }
            for i, t in enumerate(top_tracks_out)
        ]
    else:
        primary_title = f"Top {cap_n} playlisturi"
        primary_items = [
            {
                "rank": i + 1,
                "title": p["name"],
                "subtitle": f"de {p.get('owner') or me['display_name']}",
                "meta": f"{p.get('total_items') or 0} piese",
                "cover_url": p.get("cover_url"),
                "url": p.get("url"),
            }
            for i, p in enumerate(playlists_raw[:cap_n])
        ]

    # Spotlight card
    spotlight: dict[str, Any] | None = None
    if show_spotlight:
        if spotlight_type == "album" and top_albums:
            alb = top_albums[0]
            spotlight = {
                "label": "Cel mai ascultat album",
                "title": alb["name"],
                "subtitle": ", ".join(alb["artists"]),
                "stat": f"{alb['plays']} piese · {alb['minutes']} min",
                "cover_url": alb.get("cover_url"),
                "url": alb.get("url"),
            }
        elif spotlight_type == "artist" and top_artists_out:
            art = top_artists_out[0]
            spotlight = {
                "label": "Cel mai ascultat artist",
                "title": art["name"],
                "subtitle": ", ".join(art["genres"][:3]) if art.get("genres") else "Top #1 în profilul tău",
                "stat": period_label,
                "cover_url": art.get("cover_url"),
                "url": art.get("url"),
            }
        elif top_tracks_out:
            tr = top_tracks_out[0]
            dur_s = int((tr.get("duration_ms") or 0) / 1000)
            dur_str = f"{dur_s // 60}:{dur_s % 60:02d}" if dur_s else ""
            stat_txt = f"{tr['plays']} ascultări înregistrate" if tr.get("plays", 0) > 1 else f"Top #1 · {dur_str}"
            spotlight = {
                "label": "Cea mai ascultată piesă",
                "title": tr["name"],
                "subtitle": ", ".join(tr["artists"]),
                "stat": stat_txt,
                "cover_url": tr.get("cover_url"),
                "url": tr.get("url"),
            }

    default_titles = {
        "recent": ("Săptămâna ta.", "Sunetul tău."),
        "short_term": ("Ultima lună.", "Sunetul tău."),
        "medium_term": ("Ultimele 6 luni.", "ADN-ul tău muzical."),
        "long_term": ("Din totdeauna.", "Clasicele tale."),
    }
    def_t, def_acc = default_titles.get(mode, ("Muzica ta.", "Sunetul tău."))
    if playlist_detail:
        def_t = f"Playlist: {playlist_detail['name']}."
        def_acc = "Statistici dedicate."

    return {
        "user": me,
        "period": mode,
        "period_label": period_label,
        "date_range_label": date_range_label,
        "title": title or def_t,
        "accent_title": accent_title or def_acc,
        "subtitle": subtitle or "Iată cum a sunat muzica ta pe SpotPilot.",
        "theme": theme if theme in THEME_PALETTES else "violet",
        "kpi": {
            "label": "Total minute ascultate" if mode == "recent" else "Minute totale în top",
            "total_minutes": total_minutes,
            "play_count": play_count,
            "delta_pct": delta_pct,
            "note": minutes_note,
        },
        "primary_section": {
            "kind": chosen_list,
            "title": primary_title,
            "items": primary_items,
        },
        "chart_style": chosen_chart,
        "genres": genres_out,
        "show_daily_chart": bool(show_daily_chart),
        "daily_minutes": daily_minutes,
        "show_user_footer": bool(show_user_footer),
        "spotlight": spotlight,
        "top_albums": top_albums,
        "top_artists": top_artists_out,
        "top_tracks": top_tracks_out,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def _svg_donut(genres: list[dict[str, Any]], accent: str) -> str:
    if not genres:
        return '<div class="empty-note">Nu sunt suficiente date de genuri pentru această selecție.</div>'

    cx, cy, r_outer, r_inner = 140, 140, 118, 44
    start_deg = -90.0
    paths: list[str] = []
    labels: list[str] = []

    for g in genres:
        pct = max(1, int(g["percent"]))
        sweep = (pct / 100.0) * 360.0
        if sweep >= 359.9:
            sweep = 359.9
        end_deg = start_deg + sweep
        sr, er = math.radians(start_deg), math.radians(end_deg)
        x1, y1 = cx + r_outer * math.cos(sr), cy + r_outer * math.sin(sr)
        x2, y2 = cx + r_outer * math.cos(er), cy + r_outer * math.sin(er)
        ix1, iy1 = cx + r_inner * math.cos(er), cy + r_inner * math.sin(er)
        ix2, iy2 = cx + r_inner * math.cos(sr), cy + r_inner * math.sin(sr)
        large = 1 if sweep > 180 else 0
        d = (
            f"M {x1:.2f} {y1:.2f} "
            f"A {r_outer} {r_outer} 0 {large} 1 {x2:.2f} {y2:.2f} "
            f"L {ix1:.2f} {iy1:.2f} "
            f"A {r_inner} {r_inner} 0 {large} 0 {ix2:.2f} {iy2:.2f} Z"
        )
        color = html_lib.escape(str(g["color"]))
        name = html_lib.escape(str(g["name"]))
        paths.append(
            f'<path d="{d}" fill="{color}" class="donut-slice" '
            f'data-label="{name}: {pct}%"><title>{name}: {pct}%</title></path>'
        )

        if pct >= 7:
            mid = math.radians(start_deg + sweep / 2.0)
            lr = (r_outer + r_inner) * 0.54
            lx, ly = cx + lr * math.cos(mid), cy + lr * math.sin(mid)
            labels.append(
                f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" dominant-baseline="central" '
                f'fill="#ffffff" font-size="14" font-weight="700">{pct}%</text>'
            )
        start_deg = end_deg

    center_logo = (
        f'<circle cx="{cx}" cy="{cy}" r="{r_inner - 3}" fill="#100e1c"/>'
        f'<g transform="translate({cx - 16}, {cy - 14})" fill="{accent}">'
        '<rect x="2" y="10" width="4" height="10" rx="2"/>'
        '<rect x="9" y="4" width="4" height="22" rx="2"/>'
        '<rect x="16" y="8" width="4" height="14" rx="2"/>'
        '<rect x="23" y="2" width="4" height="26" rx="2"/>'
        '</g>'
    )
    return (
        '<svg viewBox="0 0 280 280" class="donut-svg" role="img" aria-label="Top genuri">'
        + "".join(paths)
        + "".join(labels)
        + center_logo
        + "</svg>"
    )


def render_dashboard_html(data: dict[str, Any]) -> str:
    """Genereaza fisierul HTML autonom, responsive, inspirat de designul SpotPilot."""
    palette = THEME_PALETTES.get(str(data.get("theme")), THEME_PALETTES["violet"])
    accent = palette["accent"]
    accent_dark = palette["accent_dark"]
    glow = palette["glow"]

    esc = html_lib.escape
    user_name = esc(str(data["user"].get("display_name") or data["user"].get("id") or "user"))
    date_lbl = esc(str(data.get("date_range_label") or ""))
    period_lbl = esc(str(data.get("period_label") or ""))
    title = esc(str(data.get("title") or ""))
    accent_title = esc(str(data.get("accent_title") or ""))
    subtitle = esc(str(data.get("subtitle") or ""))

    kpi = data["kpi"]
    mins_formatted = f"{int(kpi['total_minutes']):,}".replace(",", ".")
    delta_html = ""
    if kpi.get("delta_pct") is not None:
        sign = "+" if kpi["delta_pct"] >= 0 else ""
        delta_html = f'<div class="kpi-delta">{sign}{kpi["delta_pct"]}% față de săptămâna trecută</div>'
    else:
        delta_html = f'<div class="kpi-delta muted">{esc(str(kpi.get("note") or ""))}</div>'

    prim = data["primary_section"]
    rows_html: list[str] = []
    for item in prim["items"]:
        cover = item.get("cover_url")
        img_tag = (
            f'<img src="{esc(cover)}" alt="" class="item-cover" loading="lazy"/>'
            if cover
            else '<div class="item-cover placeholder">♪</div>'
        )
        href = esc(str(item.get("url") or "#"))
        meta_part = f'<span class="item-meta">{esc(item["meta"])}</span>' if item.get("meta") else ""
        rows_html.append(
            f'<a href="{href}" target="_blank" rel="noopener" class="list-row">'
            f'<span class="rank">{item["rank"]}</span>'
            f'{img_tag}'
            f'<div class="item-text">'
            f'<div class="item-title">{esc(str(item["title"]))}</div>'
            f'<div class="item-sub">{esc(str(item["subtitle"]))} {meta_part}</div>'
            f'</div></a>'
        )

    genres = data.get("genres") or []
    donut_svg = _svg_donut(genres, accent)
    legend_html = "".join(
        f'<div class="legend-item"><span class="dot" style="background:{esc(g["color"])}"></span>'
        f'<span class="legend-name">{esc(g["name"])}</span>'
        f'<span class="legend-pct">{g["percent"]}%</span></div>'
        for g in genres
    )

    genres_card = ""
    if genres or data.get("genres") is not None:
        genres_card = (
            '<section class="card">'
            '<div class="card-head"><span class="card-ico">◔</span><h2>Top genuri ascultate</h2></div>'
            f'<div class="donut-wrap">{donut_svg}</div>'
            f'<div class="legend">{legend_html}</div>'
            '</section>'
        )

    sp = data.get("spotlight")
    spotlight_html = ""
    if sp:
        sp_img = (
            f'<img src="{esc(sp["cover_url"])}" alt="" class="sp-cover"/>'
            if sp.get("cover_url")
            else '<div class="sp-cover placeholder">♪</div>'
        )
        sp_url = esc(str(sp.get("url") or "#"))
        bars = "".join(
            f'<span style="--h:{h}px;--d:{i * 0.08:.2f}s"></span>'
            for i, h in enumerate([16, 28, 42, 24, 54, 68, 48, 76, 56, 36, 62, 44, 26, 38, 20, 14])
        )
        spotlight_html = (
            '<section class="card spotlight-card">'
            f'<div class="card-head"><span class="card-ico">♫</span><h2>{esc(sp["label"])}</h2></div>'
            '<div class="sp-body">'
            f'{sp_img}'
            '<div class="sp-info">'
            f'<div class="sp-title">{esc(sp["title"])}</div>'
            f'<div class="sp-sub">{esc(sp["subtitle"])}</div>'
            f'<div class="sp-stat">{esc(sp["stat"])}</div>'
            f'<a class="play-btn" href="{sp_url}" target="_blank" rel="noopener">▶ Ascultă din nou</a>'
            '</div>'
            f'<div class="eq-bars" aria-hidden="true">{bars}</div>'
            '</div></section>'
        )

    grid_cols = "1fr 1fr" if genres_card else "1fr"

    return f"""<!doctype html>
<html lang="ro">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1"/>
  <title>SpotPilot — {title} {accent_title}</title>
  <style>
    :root {{
      --bg: #080711;
      --card: rgba(20, 18, 38, 0.84);
      --border: rgba(255, 255, 255, 0.09);
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: {accent};
      --accent-dark: {accent_dark};
      --glow: {glow};
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 28px 18px 40px; min-height: 100vh; color: var(--text);
      font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background:
        radial-gradient(680px 420px at 85% 15%, var(--glow), transparent 65%),
        radial-gradient(520px 360px at 15% 80%, rgba(37,99,235,0.16), transparent 65%),
        var(--bg);
    }}
    .wrap {{ max-width: 920px; margin: 0 auto; }}
    .topbar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 24px; gap: 12px; flex-wrap: wrap; }}
    .brand {{ display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 24px; letter-spacing: -0.02em; }}
    .brand-mark {{ width: 34px; height: 34px; border-radius: 10px; background: rgba(139,92,246,0.14); border: 1px solid rgba(139,92,246,0.35); display: grid; place-items: center; }}
    .date-pill {{ text-align: right; }}
    .date-main {{ color: var(--accent); font-weight: 700; font-size: 13px; letter-spacing: 0.06em; }}
    .date-sub {{ color: var(--muted); font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; }}
    .hero {{ display: flex; justify-content: space-between; align-items: center; gap: 20px; margin-bottom: 22px; flex-wrap: wrap; }}
    .hero h1 {{ margin: 0; font-size: clamp(32px, 5vw, 46px); line-height: 1.05; letter-spacing: -0.03em; }}
    .hero h1 .acc {{ display: block; color: var(--accent); }}
    .hero-sub {{ margin: 10px 0 0; color: var(--muted); font-size: 15px; }}
    .kpi-card {{
      display: flex; align-items: center; gap: 16px; padding: 16px 22px; min-width: 270px;
      background: var(--card); border: 1px solid var(--border); border-radius: 18px;
      box-shadow: 0 12px 36px rgba(0,0,0,0.4);
    }}
    .kpi-badge {{
      width: 50px; height: 50px; border-radius: 999px; flex-shrink: 0;
      background: linear-gradient(135deg, var(--accent), var(--accent-dark));
      display: grid; place-items: center; box-shadow: 0 0 24px var(--glow);
    }}
    .kpi-label {{ color: var(--muted); font-size: 12px; }}
    .kpi-value {{ font-size: 30px; font-weight: 800; letter-spacing: -0.02em; line-height: 1.15; }}
    .kpi-delta {{ font-size: 12px; color: var(--accent); font-weight: 600; margin-top: 2px; }}
    .kpi-delta.muted {{ color: var(--muted); font-weight: 400; }}
    .grid {{ display: grid; grid-template-columns: {grid_cols}; gap: 18px; margin-bottom: 18px; }}
    @media (max-width: 720px) {{ .grid {{ grid-template-columns: 1fr; }} }}
    .card {{
      background: var(--card); border: 1px solid var(--border); border-radius: 20px; padding: 20px;
      backdrop-filter: blur(10px); box-shadow: 0 16px 40px rgba(0,0,0,0.35);
    }}
    .card-head {{ display: flex; align-items: center; gap: 10px; margin-bottom: 16px; }}
    .card-ico {{
      width: 28px; height: 28px; border-radius: 8px; background: rgba(139,92,246,0.18);
      color: var(--accent); display: grid; place-items: center; font-size: 14px;
    }}
    .card-head h2 {{ margin: 0; font-size: 16px; font-weight: 700; }}
    .list-row {{
      display: flex; align-items: center; gap: 12px; padding: 9px 10px; border-radius: 12px;
      text-decoration: none; color: inherit; transition: background 0.15s ease;
    }}
    .list-row:hover {{ background: rgba(255,255,255,0.06); }}
    .rank {{ width: 18px; color: var(--accent); font-weight: 800; font-size: 18px; text-align: center; flex-shrink: 0; }}
    .item-cover {{ width: 50px; height: 50px; border-radius: 8px; object-fit: cover; flex-shrink: 0; background: #1e1b33; }}
    .item-cover.placeholder {{ display: grid; place-items: center; color: var(--accent); font-size: 20px; }}
    .item-text {{ min-width: 0; }}
    .item-title {{ font-weight: 700; font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .item-sub {{ color: var(--muted); font-size: 12px; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .item-meta {{ color: var(--accent); margin-left: 6px; font-weight: 600; }}
    .donut-wrap {{ display: flex; justify-content: center; margin: 4px 0 14px; }}
    .donut-svg {{ width: 225px; height: 225px; }}
    .donut-slice {{ transition: opacity 0.15s ease, transform 0.15s ease; transform-origin: 140px 140px; cursor: pointer; }}
    .donut-slice:hover {{ opacity: 0.9; transform: scale(1.02); }}
    .legend {{ display: grid; gap: 8px; max-width: 240px; margin: 0 auto; }}
    .legend-item {{ display: flex; align-items: center; gap: 10px; font-size: 13px; }}
    .dot {{ width: 11px; height: 11px; border-radius: 999px; flex-shrink: 0; }}
    .legend-name {{ flex: 1; color: #e2e8f0; }}
    .legend-pct {{ color: var(--muted); font-weight: 600; }}
    .spotlight-card .sp-body {{ display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }}
    .sp-cover {{ width: 92px; height: 92px; border-radius: 12px; object-fit: cover; background: #1e1b33; flex-shrink: 0; }}
    .sp-cover.placeholder {{ display: grid; place-items: center; color: var(--accent); font-size: 32px; }}
    .sp-info {{ flex: 1; min-width: 200px; }}
    .sp-title {{ font-size: 20px; font-weight: 800; }}
    .sp-sub {{ color: var(--muted); font-size: 14px; margin-top: 2px; }}
    .sp-stat {{ color: var(--accent); font-size: 13px; font-weight: 600; margin-top: 6px; }}
    .play-btn {{
      display: inline-block; margin-top: 10px; padding: 8px 16px; border-radius: 10px;
      background: linear-gradient(135deg, var(--accent), var(--accent-dark));
      color: #fff; text-decoration: none; font-size: 13px; font-weight: 700;
    }}
    .eq-bars {{ display: flex; align-items: center; gap: 5px; height: 80px; padding: 0 6px; }}
    .eq-bars span {{
      width: 5px; height: var(--h); border-radius: 999px;
      background: linear-gradient(180deg, var(--accent), rgba(139,92,246,0.2));
      animation: pulse 1.4s ease-in-out var(--d) infinite alternate;
    }}
    @keyframes pulse {{ from {{ transform: scaleY(0.55); opacity: 0.7; }} to {{ transform: scaleY(1); opacity: 1; }} }}
    .footer {{
      margin-top: 18px; display: flex; justify-content: space-between; align-items: center;
      color: var(--muted); font-size: 12px; flex-wrap: wrap; gap: 8px;
    }}
    .spotify-badge {{ display: flex; align-items: center; gap: 6px; font-weight: 700; color: #e2e8f0; }}
    .empty-note {{ color: var(--muted); font-size: 13px; padding: 24px 0; text-align: center; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div class="brand">
        <div class="brand-mark">
          <svg width="20" height="20" viewBox="0 0 28 28" fill="{accent}">
            <rect x="2" y="10" width="4" height="10" rx="2"/>
            <rect x="9" y="4" width="4" height="20" rx="2"/>
            <rect x="16" y="7" width="4" height="14" rx="2"/>
            <rect x="23" y="2" width="4" height="24" rx="2"/>
          </svg>
        </div>
        <span>SpotPilot</span>
      </div>
      <div class="date-pill">
        <div class="date-main">{date_lbl}</div>
        <div class="date-sub">{period_lbl}</div>
      </div>
    </header>

    <section class="hero">
      <div>
        <h1>{title}<span class="acc">{accent_title}</span></h1>
        <p class="hero-sub">{subtitle}</p>
      </div>
      <div class="kpi-card">
        <div class="kpi-badge">
          <svg width="22" height="22" viewBox="0 0 28 28" fill="#ffffff">
            <rect x="2" y="10" width="4" height="10" rx="2"/>
            <rect x="9" y="4" width="4" height="20" rx="2"/>
            <rect x="16" y="7" width="4" height="14" rx="2"/>
            <rect x="23" y="2" width="4" height="24" rx="2"/>
          </svg>
        </div>
        <div>
          <div class="kpi-label">{esc(kpi["label"])}</div>
          <div class="kpi-value">{mins_formatted}</div>
          {delta_html}
        </div>
      </div>
    </section>

    <main class="grid">
      <section class="card">
        <div class="card-head"><span class="card-ico">◎</span><h2>{esc(prim["title"])}</h2></div>
        {"".join(rows_html) if rows_html else '<div class="empty-note">Niciun element găsit pentru filtrele alese.</div>'}
      </section>
      {genres_card}
    </main>

    {spotlight_html}

    <footer class="footer">
      <div class="spotify-badge">● Spotify Web API</div>
      <div>Statistici generate pentru @{user_name} • {esc(data["generated_at"])}</div>
    </footer>
  </div>
</body>
</html>"""


def generate_dashboard(
    client: SpotifyClient,
    *,
    period: str = "recent",
    start_date: str | None = None,
    end_date: str | None = None,
    title: str | None = None,
    accent_title: str | None = None,
    subtitle: str | None = None,
    primary_list: str = "albums",
    spotlight_type: str = "track",
    chart_style: str = "donut",
    top_n: int = 5,
    theme: str = "violet",
    playlist_id: str | None = None,
    artist_filter: str | None = None,
    show_genres: bool = True,
    show_spotlight: bool = True,
    show_daily_chart: bool = False,
    show_user_footer: bool = True,
    output_format: str = "png",
    out_path: str | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Construieste datele reale din Spotify API si genereaza dashboard-ul in format PNG (implicit)."""
    fmt = (output_format or "png").strip().lower()
    if fmt not in ("png", "html", "both"):
        raise ValueError("output_format trebuie sa fie 'png', 'html' sau 'both'.")

    data = build_dashboard_data(
        client,
        period=period,
        start_date=start_date,
        end_date=end_date,
        title=title,
        accent_title=accent_title,
        subtitle=subtitle,
        primary_list=primary_list,
        spotlight_type=spotlight_type,
        chart_style=chart_style,
        top_n=top_n,
        theme=theme,
        playlist_id=playlist_id,
        artist_filter=artist_filter,
        show_genres=show_genres,
        show_spotlight=show_spotlight,
        show_daily_chart=show_daily_chart,
        show_user_footer=show_user_footer,
    )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    png_path: Path | None = None
    html_path: Path | None = None

    if fmt in ("png", "both"):
        from .dashboard_png import render_dashboard_png

        if out_path and fmt == "png":
            png_dest = Path(out_path).expanduser().resolve()
        elif out_path and fmt == "both":
            p = Path(out_path).expanduser().resolve()
            png_dest = p.with_suffix(".png")
        else:
            png_dest = (_dashboards_dir() / f"spotpilot_dashboard_{stamp}.png").resolve()
        png_path = render_dashboard_png(data, png_dest)

    if fmt in ("html", "both"):
        html_doc = render_dashboard_html(data)
        if out_path and fmt == "html":
            html_dest = Path(out_path).expanduser().resolve()
        elif out_path and fmt == "both":
            p = Path(out_path).expanduser().resolve()
            html_dest = p.with_suffix(".html")
        else:
            html_dest = (_dashboards_dir() / f"spotpilot_dashboard_{stamp}.html").resolve()
        html_dest.parent.mkdir(parents=True, exist_ok=True)
        html_dest.write_text(html_doc, encoding="utf-8")
        html_path = html_dest

    opened = False
    open_target = png_path or html_path
    if open_browser and open_target is not None:
        opened = bool(webbrowser.open(open_target.as_uri()))

    result: dict[str, Any] = {
        "format": fmt,
        "png_path": str(png_path) if png_path else None,
        "html_path": str(html_path) if html_path else None,
        "opened_in_browser": opened,
        "data": data,
    }
    return result
