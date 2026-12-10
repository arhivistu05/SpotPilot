"""Operatii de scriere pe playlisturi si librarie Spotify (cu confirmare explicita)."""

from __future__ import annotations

import re
from typing import Any

from .client import SpotifyAPIError, SpotifyClient
from .config import auto_confirm_enabled
from .library import format_playlist

_URL_RE = re.compile(r"https?://open\.spotify\.com/(track|episode|album|artist|playlist)/([A-Za-z0-9]+)")
_URI_RE = re.compile(r"spotify:(track|episode|album|artist|playlist):([A-Za-z0-9]+)")
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")


class NeedsConfirmationError(RuntimeError):
    """Actiunea modifica contul Spotify si necesita confirmare explicita (`confirm=True` / `--yes`)."""

    def __init__(self, action: str, preview: dict[str, Any]) -> None:
        self.action = action
        self.preview = preview
        super().__init__(
            f"Confirmare necesara pentru '{action}'. Afiseaza detaliile utilizatorului si "
            "reapeleaza cu confirm=True (CLI: --yes)."
        )


def normalize_spotify_uri(value: str, *, default_type: str = "track") -> str:
    """Converteste URL Spotify, URI sau ID brut in URI canonic `spotify:<type>:<id>`."""
    text = value.strip()
    if not text:
        raise ValueError("URI / ID Spotify gol.")
    m_uri = _URI_RE.fullmatch(text)
    if m_uri:
        return f"spotify:{m_uri.group(1)}:{m_uri.group(2)}"
    m_url = _URL_RE.search(text)
    if m_url:
        return f"spotify:{m_url.group(1)}:{m_url.group(2)}"
    if _BARE_ID_RE.fullmatch(text):
        return f"spotify:{default_type}:{text}"
    raise ValueError(f"Format invalid pentru item Spotify: '{value}'. Foloseste URI (spotify:track:...), URL sau ID.")


def normalize_uri_list(values: list[str], *, default_type: str = "track") -> list[str]:
    return [normalize_spotify_uri(v, default_type=default_type) for v in values if v and v.strip()]


def _require_confirmation(confirm: bool, action: str, preview: dict[str, Any]) -> None:
    if confirm or auto_confirm_enabled():
        return
    raise NeedsConfirmationError(action, preview)


def _chunked(items: list[str], size: int = 100):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def create_playlist(
    client: SpotifyClient,
    *,
    name: str,
    description: str = "",
    public: bool = False,
    collaborative: bool = False,
    uris: list[str] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Numele playlistului nu poate fi gol.")
    if collaborative and public:
        raise ValueError("Un playlist colaborativ trebuie sa fie privat (`public=False`).")
    normalized_uris = normalize_uri_list(uris or [])

    _require_confirmation(
        confirm,
        "create_playlist",
        {
            "name": clean_name,
            "description": description,
            "public": public,
            "collaborative": collaborative,
            "track_count": len(normalized_uris),
            "uris": normalized_uris[:20],
        },
    )

    payload: dict[str, Any] = {
        "name": clean_name,
        "public": bool(public),
        "collaborative": bool(collaborative),
    }
    if description:
        payload["description"] = description

    created = client.post("/me/playlists", json_body=payload)
    playlist_id = created["id"]
    added_batches = 0
    if normalized_uris:
        add_result = add_tracks(client, playlist_id=playlist_id, uris=normalized_uris, confirm=True)
        added_batches = add_result["batches"]
        created_snapshot = add_result.get("snapshot_id") or created.get("snapshot_id")
    else:
        created_snapshot = created.get("snapshot_id")

    formatted = format_playlist(created)
    formatted["snapshot_id"] = created_snapshot
    formatted["added_count"] = len(normalized_uris)
    formatted["batches"] = added_batches
    return formatted


def add_tracks(
    client: SpotifyClient,
    *,
    playlist_id: str,
    uris: list[str],
    position: int | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    normalized = normalize_uri_list(uris)
    if not normalized:
        raise ValueError("Lista de piese/URI-uri este goala.")

    _require_confirmation(
        confirm,
        "add_tracks",
        {
            "playlist_id": playlist_id,
            "count": len(normalized),
            "position": position,
            "uris": normalized[:20],
        },
    )

    snapshot_id: str | None = None
    batches = 0
    cur_pos = position
    for chunk in _chunked(normalized, 100):
        body: dict[str, Any] = {"uris": chunk}
        if cur_pos is not None:
            body["position"] = cur_pos
            cur_pos += len(chunk)
        try:
            res = client.post(f"/playlists/{playlist_id}/items", json_body=body)
        except SpotifyAPIError as exc:
            if exc.status_code != 404:
                raise
            res = client.post(f"/playlists/{playlist_id}/tracks", json_body=body)
        snapshot_id = res.get("snapshot_id") or snapshot_id
        batches += 1

    return {
        "playlist_id": playlist_id,
        "added_count": len(normalized),
        "batches": batches,
        "snapshot_id": snapshot_id,
    }


def remove_tracks(
    client: SpotifyClient,
    *,
    playlist_id: str,
    uris: list[str],
    snapshot_id: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    normalized = normalize_uri_list(uris)
    if not normalized:
        raise ValueError("Lista de piese/URI-uri de sters este goala.")

    _require_confirmation(
        confirm,
        "remove_tracks",
        {
            "playlist_id": playlist_id,
            "count": len(normalized),
            "uris": normalized[:20],
        },
    )

    cur_snapshot = snapshot_id
    batches = 0
    for chunk in _chunked(normalized, 100):
        items_payload: dict[str, Any] = {"items": [{"uri": u} for u in chunk]}
        if cur_snapshot:
            items_payload["snapshot_id"] = cur_snapshot
        try:
            res = client.delete(f"/playlists/{playlist_id}/items", json_body=items_payload)
        except SpotifyAPIError as exc:
            if exc.status_code != 404:
                raise
            tracks_payload: dict[str, Any] = {"tracks": [{"uri": u} for u in chunk]}
            if cur_snapshot:
                tracks_payload["snapshot_id"] = cur_snapshot
            res = client.delete(f"/playlists/{playlist_id}/tracks", json_body=tracks_payload)
        cur_snapshot = res.get("snapshot_id") or cur_snapshot
        batches += 1

    return {
        "playlist_id": playlist_id,
        "removed_count": len(normalized),
        "batches": batches,
        "snapshot_id": cur_snapshot,
    }


def update_playlist(
    client: SpotifyClient,
    *,
    playlist_id: str,
    name: str | None = None,
    description: str | None = None,
    public: bool | None = None,
    collaborative: bool | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if name is not None:
        clean = name.strip()
        if not clean:
            raise ValueError("Numele playlistului nu poate fi gol.")
        payload["name"] = clean
    if description is not None:
        payload["description"] = description
    if public is not None:
        payload["public"] = bool(public)
    if collaborative is not None:
        payload["collaborative"] = bool(collaborative)
    if not payload:
        raise ValueError("Specifica cel putin un camp de actualizat (name, description, public, collaborative).")
    if payload.get("collaborative") and payload.get("public"):
        raise ValueError("Un playlist colaborativ trebuie sa fie privat (`public=False`).")

    _require_confirmation(
        confirm,
        "update_playlist",
        {"playlist_id": playlist_id, "changes": payload},
    )

    client.put(f"/playlists/{playlist_id}", json_body=payload)
    return {"updated": True, "playlist_id": playlist_id, "changes": payload}


def save_to_library(
    client: SpotifyClient,
    *,
    uris: list[str],
    confirm: bool = False,
) -> dict[str, Any]:
    normalized = normalize_uri_list(uris)
    if not normalized:
        raise ValueError("Lista de URI-uri de salvat este goala.")

    _require_confirmation(
        confirm,
        "save_to_library",
        {"count": len(normalized), "uris": normalized[:20]},
    )

    batches = 0
    for chunk in _chunked(normalized, 40):
        client.put("/me/library", uris=",".join(chunk))
        batches += 1
    return {"saved": True, "count": len(normalized), "batches": batches}


def remove_from_library(
    client: SpotifyClient,
    *,
    uris: list[str],
    confirm: bool = False,
) -> dict[str, Any]:
    normalized = normalize_uri_list(uris)
    if not normalized:
        raise ValueError("Lista de URI-uri de eliminat este goala.")

    _require_confirmation(
        confirm,
        "remove_from_library",
        {"count": len(normalized), "uris": normalized[:20]},
    )

    batches = 0
    for chunk in _chunked(normalized, 40):
        client.delete("/me/library", uris=",".join(chunk))
        batches += 1
    return {"removed": True, "count": len(normalized), "batches": batches}
