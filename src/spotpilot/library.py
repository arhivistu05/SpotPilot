"""Citire din libraria utilizatorului si din catalogul Spotify."""

from __future__ import annotations

from typing import Any

from .client import SpotifyAPIError, SpotifyClient


def _external_url(obj: dict[str, Any] | None) -> str | None:
    if not isinstance(obj, dict):
        return None
    urls = obj.get("external_urls")
    if isinstance(urls, dict):
        return urls.get("spotify")
    return None


def _pick_cover_url(obj: dict[str, Any] | None, *, prefer_width: int = 300) -> str | None:
    if not isinstance(obj, dict):
        return None
    images = [im for im in (obj.get("images") or []) if isinstance(im, dict) and im.get("url")]
    if not images:
        return None
    sized = [im for im in images if isinstance(im.get("width"), (int, float))]
    if sized:
        best = min(sized, key=lambda im: abs(float(im["width"]) - prefer_width))
        return str(best["url"])
    return str(images[0]["url"])


def format_artist(artist: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": artist.get("id"),
        "name": artist.get("name"),
        "uri": artist.get("uri"),
        "url": _external_url(artist),
    }
    if artist.get("genres") is not None:
        out["genres"] = artist.get("genres") or []
    followers = artist.get("followers")
    if isinstance(followers, dict) and followers.get("total") is not None:
        out["followers"] = followers["total"]
    if artist.get("popularity") is not None:
        out["popularity"] = artist.get("popularity")
    return out


def format_album(album: dict[str, Any]) -> dict[str, Any]:
    artists = [a.get("name") for a in (album.get("artists") or []) if isinstance(a, dict) and a.get("name")]
    return {
        "id": album.get("id"),
        "name": album.get("name"),
        "artists": artists,
        "album_type": album.get("album_type"),
        "release_date": album.get("release_date"),
        "total_tracks": album.get("total_tracks"),
        "cover_url": _pick_cover_url(album),
        "uri": album.get("uri"),
        "url": _external_url(album),
    }


def format_track(track: dict[str, Any], *, added_at: str | None = None) -> dict[str, Any]:
    artists = [
        {"id": a.get("id"), "name": a.get("name"), "uri": a.get("uri")}
        for a in (track.get("artists") or [])
        if isinstance(a, dict)
    ]
    album = track.get("album") if isinstance(track.get("album"), dict) else {}
    out: dict[str, Any] = {
        "id": track.get("id"),
        "name": track.get("name"),
        "artists": [a["name"] for a in artists if a.get("name")],
        "artist_ids": [a["id"] for a in artists if a.get("id")],
        "album": album.get("name"),
        "album_id": album.get("id"),
        "release_date": album.get("release_date"),
        "cover_url": _pick_cover_url(album),
        "duration_ms": track.get("duration_ms"),
        "explicit": track.get("explicit"),
        "uri": track.get("uri"),
        "url": _external_url(track),
    }
    if track.get("popularity") is not None:
        out["popularity"] = track.get("popularity")
    if added_at is not None:
        out["added_at"] = added_at
    return out


def format_playlist(playlist: dict[str, Any]) -> dict[str, Any]:
    owner = playlist.get("owner") if isinstance(playlist.get("owner"), dict) else {}
    items_meta = playlist.get("items") or playlist.get("tracks") or {}
    total = items_meta.get("total") if isinstance(items_meta, dict) else None
    return {
        "id": playlist.get("id"),
        "name": playlist.get("name"),
        "description": playlist.get("description") or "",
        "public": playlist.get("public"),
        "collaborative": playlist.get("collaborative"),
        "owner": owner.get("display_name") or owner.get("id"),
        "owner_id": owner.get("id"),
        "total_items": total,
        "cover_url": _pick_cover_url(playlist),
        "snapshot_id": playlist.get("snapshot_id"),
        "uri": playlist.get("uri"),
        "url": _external_url(playlist),
    }


def _format_playlist_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    item = entry.get("item") or entry.get("track")
    if not isinstance(item, dict):
        return None
    item_type = item.get("type") or ("episode" if "show" in item else "track")
    if item_type == "track":
        formatted = format_track(item, added_at=entry.get("added_at"))
        formatted["type"] = "track"
        return formatted
    return {
        "type": item_type,
        "id": item.get("id"),
        "name": item.get("name"),
        "duration_ms": item.get("duration_ms"),
        "uri": item.get("uri"),
        "url": _external_url(item),
        "added_at": entry.get("added_at"),
    }


def _paginate_offset(
    client: SpotifyClient,
    path: str,
    *,
    max_items: int = 100,
    page_size: int = 50,
    extra_params: dict[str, Any] | None = None,
) -> list[Any]:
    results: list[Any] = []
    offset = 0
    cap = max(1, max_items)
    step = min(max(1, page_size), cap)
    while len(results) < cap:
        batch_limit = min(step, cap - len(results))
        params = dict(extra_params or {})
        params["limit"] = batch_limit
        params["offset"] = offset
        page = client.request("GET", path, params=params)
        items = page.get("items") or []
        results.extend(items)
        if not page.get("next") or len(items) < batch_limit:
            break
        offset += len(items)
    return results[:cap]


def whoami(client: SpotifyClient) -> dict[str, Any]:
    me = client.get("/me")
    followers = me.get("followers") if isinstance(me.get("followers"), dict) else {}
    return {
        "id": me.get("id"),
        "display_name": me.get("display_name") or me.get("id"),
        "email": me.get("email"),
        "country": me.get("country"),
        "product": me.get("product"),
        "followers": followers.get("total"),
        "uri": me.get("uri"),
        "url": _external_url(me),
    }


def list_playlists(
    client: SpotifyClient,
    *,
    max_items: int = 100,
    owned_only: bool = False,
) -> list[dict[str, Any]]:
    raw = _paginate_offset(client, "/me/playlists", max_items=max_items, page_size=50)
    playlists = [format_playlist(p) for p in raw if isinstance(p, dict)]
    if owned_only:
        me_id = whoami(client).get("id")
        playlists = [p for p in playlists if p.get("owner_id") == me_id]
    return playlists


def get_playlist(
    client: SpotifyClient,
    playlist_id: str,
    *,
    include_items: bool = True,
    max_items: int = 100,
    market: str | None = None,
) -> dict[str, Any]:
    effective_market = market or client.market
    meta = client.get(f"/playlists/{playlist_id}", market=effective_market)
    result = format_playlist(meta)
    if not include_items:
        return result

    # Spotify Web API 2026 foloseste `/playlists/{id}/items`; fallback la `/tracks` doar la 404.
    try:
        raw_items = _paginate_offset(
            client,
            f"/playlists/{playlist_id}/items",
            max_items=max_items,
            page_size=50,
            extra_params={"market": effective_market},
        )
    except SpotifyAPIError as exc:
        if exc.status_code != 404:
            raise
        raw_items = _paginate_offset(
            client,
            f"/playlists/{playlist_id}/tracks",
            max_items=max_items,
            page_size=50,
            extra_params={"market": effective_market},
        )

    formatted_items = []
    for entry in raw_items:
        item = _format_playlist_entry(entry)
        if item is not None:
            formatted_items.append(item)
    result["items"] = formatted_items
    result["returned_items"] = len(formatted_items)
    return result


def liked_tracks(
    client: SpotifyClient,
    *,
    max_items: int = 50,
    market: str | None = None,
) -> list[dict[str, Any]]:
    raw = _paginate_offset(
        client,
        "/me/tracks",
        max_items=max_items,
        page_size=50,
        extra_params={"market": market or client.market},
    )
    tracks: list[dict[str, Any]] = []
    for entry in raw:
        if isinstance(entry, dict) and isinstance(entry.get("track"), dict):
            tracks.append(format_track(entry["track"], added_at=entry.get("added_at")))
    return tracks


def saved_albums(
    client: SpotifyClient,
    *,
    max_items: int = 50,
    market: str | None = None,
) -> list[dict[str, Any]]:
    raw = _paginate_offset(
        client,
        "/me/albums",
        max_items=max_items,
        page_size=50,
        extra_params={"market": market or client.market},
    )
    albums: list[dict[str, Any]] = []
    for entry in raw:
        if isinstance(entry, dict) and isinstance(entry.get("album"), dict):
            alb = format_album(entry["album"])
            alb["added_at"] = entry.get("added_at")
            albums.append(alb)
    return albums


def followed_artists(client: SpotifyClient, *, max_items: int = 50) -> list[dict[str, Any]]:
    artists: list[dict[str, Any]] = []
    after: str | None = None
    cap = max(1, max_items)
    while len(artists) < cap:
        batch = min(50, cap - len(artists))
        data = client.get("/me/following", type="artist", limit=batch, after=after)
        block = data.get("artists") if isinstance(data.get("artists"), dict) else {}
        items = block.get("items") or []
        artists.extend(format_artist(a) for a in items if isinstance(a, dict))
        cursors = block.get("cursors") if isinstance(block.get("cursors"), dict) else {}
        next_after = cursors.get("after")
        if not block.get("next") or not next_after or not items:
            break
        after = next_after
    return artists[:cap]


def top_items(
    client: SpotifyClient,
    *,
    item_type: str = "tracks",
    time_range: str = "medium_term",
    limit: int = 20,
) -> list[dict[str, Any]]:
    kind = item_type.strip().lower()
    if kind not in ("tracks", "artists"):
        raise ValueError("item_type trebuie sa fie 'tracks' sau 'artists'.")
    if time_range not in ("short_term", "medium_term", "long_term"):
        raise ValueError("time_range trebuie sa fie 'short_term', 'medium_term' sau 'long_term'.")
    cap = min(max(1, limit), 50)
    data = client.get(f"/me/top/{kind}", time_range=time_range, limit=cap)
    items = data.get("items") or []
    if kind == "tracks":
        return [format_track(t) for t in items if isinstance(t, dict)]
    return [format_artist(a) for a in items if isinstance(a, dict)]


def recently_played(client: SpotifyClient, *, limit: int = 25) -> list[dict[str, Any]]:
    cap = min(max(1, limit), 50)
    data = client.get("/me/player/recently-played", limit=cap)
    out: list[dict[str, Any]] = []
    for entry in data.get("items") or []:
        if isinstance(entry, dict) and isinstance(entry.get("track"), dict):
            tr = format_track(entry["track"])
            tr["played_at"] = entry.get("played_at")
            out.append(tr)
    return out


def now_playing(client: SpotifyClient) -> dict[str, Any]:
    """Returneaza piesa care canta acum pe Spotify (necesita scope `user-read-currently-playing`)."""
    data = client.get("/me/player/currently-playing")
    if not data or not isinstance(data, dict) or not isinstance(data.get("item"), dict):
        return {"is_playing": False, "track": None}
    tr = format_track(data["item"])
    return {
        "is_playing": bool(data.get("is_playing")),
        "progress_ms": data.get("progress_ms"),
        "timestamp": data.get("timestamp"),
        "track": tr,
    }


def check_library(client: SpotifyClient, uris: list[str]) -> list[dict[str, Any]]:
    """Verifica daca URI-urile date sunt salvate in libraria utilizatorului (`/me/library/contains`)."""
    clean = [u.strip() for u in uris if u.strip()]
    if not clean:
        return []
    joined = ",".join(clean[:40])
    try:
        flags = client.get("/me/library/contains", uris=joined)
    except SpotifyAPIError as exc:
        if exc.status_code != 404:
            raise
        flags = client.get("/me/library", uris=joined)
    if isinstance(flags, list):
        return [{"uri": u, "saved": bool(f)} for u, f in zip(clean, flags)]
    return [{"uri": u, "saved": False} for u in clean]


def search(
    client: SpotifyClient,
    query: str,
    *,
    types: tuple[str, ...] = ("track",),
    limit: int = 10,
    market: str | None = None,
) -> dict[str, Any]:
    valid_types = {"track", "album", "artist", "playlist", "show", "episode"}
    selected = [t.strip().lower() for t in types if t.strip()]
    invalid = [t for t in selected if t not in valid_types]
    if invalid:
        raise ValueError(f"Tipuri de cautare invalide: {', '.join(invalid)}")
    if not selected:
        selected = ["track"]

    cap = min(max(1, limit), 50)
    data = client.get(
        "/search",
        q=query,
        type=",".join(selected),
        limit=cap,
        market=market or client.market,
    )
    out: dict[str, Any] = {"query": query}
    if "track" in data:
        out["tracks"] = [format_track(t) for t in (data["track"] if False else data["tracks"].get("items") or []) if isinstance(t, dict)]
    if "tracks" in data and "tracks" not in out:
        out["tracks"] = [format_track(t) for t in (data["tracks"].get("items") or []) if isinstance(t, dict)]
    if "albums" in data:
        out["albums"] = [format_album(a) for a in (data["albums"].get("items") or []) if isinstance(a, dict)]
    if "artists" in data:
        out["artists"] = [format_artist(a) for a in (data["artists"].get("items") or []) if isinstance(a, dict)]
    if "playlists" in data:
        out["playlists"] = [format_playlist(p) for p in (data["playlists"].get("items") or []) if isinstance(p, dict)]
    if "shows" in data:
        out["shows"] = [
            {"id": s.get("id"), "name": s.get("name"), "publisher": s.get("publisher"), "uri": s.get("uri"), "url": _external_url(s)}
            for s in (data["shows"].get("items") or []) if isinstance(s, dict)
        ]
    if "episodes" in data:
        out["episodes"] = [
            {"id": e.get("id"), "name": e.get("name"), "release_date": e.get("release_date"), "duration_ms": e.get("duration_ms"), "uri": e.get("uri"), "url": _external_url(e)}
            for e in (data["episodes"].get("items") or []) if isinstance(e, dict)
        ]
    return out


def get_track(client: SpotifyClient, track_id: str, *, market: str | None = None) -> dict[str, Any]:
    data = client.get(f"/tracks/{track_id}", market=market or client.market)
    return format_track(data)


def get_album(
    client: SpotifyClient,
    album_id: str,
    *,
    include_tracks: bool = True,
    market: str | None = None,
) -> dict[str, Any]:
    effective_market = market or client.market
    data = client.get(f"/albums/{album_id}", market=effective_market)
    out = format_album(data)
    if include_tracks:
        raw_tracks = _paginate_offset(
            client,
            f"/albums/{album_id}/tracks",
            max_items=100,
            page_size=50,
            extra_params={"market": effective_market},
        )
        out["tracks"] = [
            {
                "id": t.get("id"),
                "name": t.get("name"),
                "track_number": t.get("track_number"),
                "duration_ms": t.get("duration_ms"),
                "artists": [a.get("name") for a in (t.get("artists") or []) if isinstance(a, dict) and a.get("name")],
                "uri": t.get("uri"),
                "url": _external_url(t),
            }
            for t in raw_tracks if isinstance(t, dict)
        ]
    return out


def get_artist(
    client: SpotifyClient,
    artist_id: str,
    *,
    include_albums: bool = True,
    album_limit: int = 20,
) -> dict[str, Any]:
    data = client.get(f"/artists/{artist_id}")
    out = format_artist(data)
    if include_albums:
        albums = _paginate_offset(
            client,
            f"/artists/{artist_id}/albums",
            max_items=min(max(1, album_limit), 50),
            page_size=min(max(1, album_limit), 50),
            extra_params={"include_groups": "album,single"},
        )
        out["albums"] = [format_album(a) for a in albums if isinstance(a, dict)]
    return out
