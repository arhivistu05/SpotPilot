"""Server MCP (stdio) pentru Spotpilot (Spotify).

Functioneaza cu Claude Code, Codex, opencode, Antigravity si orice client MCP.
Citirile sunt marcate read-only, autentificarea/deconectarea ca operatii locale,
iar modificarile pe playlisturi/librarie necesita confirm=true.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import auth, dashboard, library, playlists, sync, vision
from .client import SpotifyClient
from .config import load_tokens
from .playlists import NeedsConfirmationError

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)
LOCAL = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

mcp = FastMCP(
    "spotpilot",
    instructions=(
        "Access the user's Spotify account and catalog via Spotpilot. "
        "If tools report no saved session, call spotify_login (opens the browser for OAuth 2.0 PKCE). "
        "Use spotify_disconnect to log out and clear local tokens. "
        "Read tools (auth_status, whoami, list_playlists, get_playlist, liked_tracks, saved_albums, "
        "followed_artists, top_items, recently_played, check_library, search_spotify, get_track, "
        "get_album, get_artist, identify_cover, compare_covers) are safe whenever the user asks. "
        "Write tools (create_playlist, add_tracks, remove_tracks, update_playlist, save_to_library, "
        "remove_from_library) require confirm=true, set ONLY after showing the user the exact target "
        "and items and receiving explicit approval in the conversation."
    ),
)

_client: SpotifyClient | None = None


def _c() -> SpotifyClient:
    global _client
    if _client is None:
        _client = SpotifyClient()
    return _client


def _optional_c() -> SpotifyClient | None:
    if _client is not None:
        return _client
    if load_tokens() is None:
        return None
    return _c()


def _reset_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def _list(values: list[Any]) -> dict[str, Any]:
    return {"count": len(values), "items": values}


def _confirm_guard(fn, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except NeedsConfirmationError as exc:
        return {
            "needs_confirmation": True,
            "action": exc.action,
            "preview": exc.preview,
            "message": str(exc),
        }


# ---------- autentificare & cont ----------


@mcp.tool(annotations=READ)
def auth_status() -> dict[str, Any]:
    """Check whether a Spotify account is currently connected and valid. Never returns tokens."""
    return auth.status()


@mcp.tool(annotations=READ)
def whoami() -> dict[str, Any]:
    """Return the connected Spotify user's profile (display name, id, country, product, followers)."""
    return library.whoami(_c())


@mcp.tool(annotations=LOCAL)
def spotify_login(
    method: str = "auto",
    client_id: str | None = None,
    redirect_uri: str | None = None,
    timeout_s: int = 300,
    show_dialog: bool = False,
    callback_input: str | None = None,
) -> dict[str, Any]:
    """Connect to Spotify in the browser via OAuth 2.0 PKCE and save tokens securely.
    method='auto' opens the default browser and catches the http://127.0.0.1 callback.
    method='playwright' uses an isolated browser profile in ~/.spotpilot/browser-profile.
    method='manual' accepts a pasted callback_input URL or code.
    """
    _reset_client()
    return auth.authenticate(
        method=method,
        client_id=client_id,
        redirect_uri=redirect_uri,
        timeout_s=timeout_s,
        show_dialog=show_dialog,
        callback_input=callback_input,
    )


@mcp.tool(annotations=LOCAL)
def spotify_disconnect(forget_browser: bool = False) -> dict[str, Any]:
    """Disconnect Spotpilot from Spotify by deleting saved tokens (and optionally the browser profile)."""
    _reset_client()
    return auth.disconnect(forget_browser=forget_browser)


# ---------- librarie & profil ----------


@mcp.tool(annotations=READ)
def list_playlists(max_items: int = 100, owned_only: bool = False) -> dict[str, Any]:
    """List the user's Spotify playlists. Set owned_only=true to return only playlists owned by the user."""
    return _list(library.list_playlists(_c(), max_items=max_items, owned_only=owned_only))


@mcp.tool(annotations=READ)
def get_playlist(
    playlist_id: str,
    include_items: bool = True,
    max_items: int = 100,
    market: str | None = None,
) -> dict[str, Any]:
    """Get metadata and tracks/items of a Spotify playlist by playlist_id."""
    return library.get_playlist(
        _c(),
        playlist_id,
        include_items=include_items,
        max_items=max_items,
        market=market,
    )


@mcp.tool(annotations=READ)
def liked_tracks(max_items: int = 50, market: str | None = None) -> dict[str, Any]:
    """Read the user's saved (liked) tracks from their Spotify library."""
    return _list(library.liked_tracks(_c(), max_items=max_items, market=market))


@mcp.tool(annotations=READ)
def saved_albums(max_items: int = 50, market: str | None = None) -> dict[str, Any]:
    """Read the user's saved albums from their Spotify library."""
    return _list(library.saved_albums(_c(), max_items=max_items, market=market))


@mcp.tool(annotations=READ)
def followed_artists(max_items: int = 50) -> dict[str, Any]:
    """List artists followed by the user on Spotify."""
    return _list(library.followed_artists(_c(), max_items=max_items))


@mcp.tool(annotations=READ)
def top_items(
    item_type: str = "tracks",
    time_range: str = "medium_term",
    limit: int = 20,
) -> dict[str, Any]:
    """Read the user's top tracks or top artists.
    item_type: 'tracks' or 'artists'.
    time_range: 'short_term' (~4 weeks), 'medium_term' (~6 months), 'long_term' (~1+ year).
    """
    return _list(library.top_items(_c(), item_type=item_type, time_range=time_range, limit=limit))


@mcp.tool(annotations=READ)
def recently_played(limit: int = 25) -> dict[str, Any]:
    """Read the user's recently played tracks on Spotify."""
    return _list(library.recently_played(_c(), limit=limit))


@mcp.tool(annotations=READ)
def now_playing() -> dict[str, Any]:
    """Return the track currently playing on Spotify (requires user-read-currently-playing scope)."""
    return library.now_playing(_c())


@mcp.tool(annotations=LOCAL)
def sync_history(limit: int = 50) -> dict[str, Any]:
    """Fetch recent Spotify plays and append new ones into ~/.spotpilot/history.json."""
    return sync.sync_recent_plays(_c(), limit=limit)


@mcp.tool(annotations=LOCAL)
def import_history(path: str) -> dict[str, Any]:
    """Import Spotify Extended Streaming History (ZIP, folder, or JSON) into ~/.spotpilot/history.json."""
    return sync.import_streaming_history(path)


@mcp.tool(annotations=READ)
def check_library(uris: list[str]) -> dict[str, Any]:
    """Check whether the given Spotify URIs (e.g. spotify:track:...) are saved in the user's library."""
    return _list(library.check_library(_c(), uris))


# ---------- catalog Spotify ----------


@mcp.tool(annotations=READ)
def search_spotify(
    query: str,
    types: list[str] | None = None,
    limit: int = 10,
    market: str | None = None,
) -> dict[str, Any]:
    """Search Spotify for tracks, albums, artists, playlists, shows, or episodes."""
    selected = tuple(types) if types else ("track",)
    return library.search(_c(), query, types=selected, limit=limit, market=market)


@mcp.tool(annotations=READ)
def get_track(track_id: str, market: str | None = None) -> dict[str, Any]:
    """Get details for a Spotify track by ID."""
    return library.get_track(_c(), track_id, market=market)


@mcp.tool(annotations=READ)
def get_album(album_id: str, include_tracks: bool = True, market: str | None = None) -> dict[str, Any]:
    """Get details and tracklist for a Spotify album by ID."""
    return library.get_album(_c(), album_id, include_tracks=include_tracks, market=market)


@mcp.tool(annotations=READ)
def get_artist(artist_id: str, include_albums: bool = True, album_limit: int = 20) -> dict[str, Any]:
    """Get details and releases for a Spotify artist by ID."""
    return library.get_artist(_c(), artist_id, include_albums=include_albums, album_limit=album_limit)


@mcp.tool(annotations=READ)
def identify_cover(
    image_source: str,
    query_hint: str | None = None,
    query_hints: list[str] | None = None,
    artist_hint: str | None = None,
    multi_cover: bool = True,
    max_regions: int = 9,
    include_library: bool = False,
    include_spotify_search: bool = True,
    include_itunes: bool = True,
    include_deezer: bool = True,
    include_musicbrainz: bool = True,
    include_metal_archives: bool = True,
    max_candidates: int = 40,
    top_k: int = 5,
) -> dict[str, Any]:
    """Identify one or multiple album covers from a local image path, http(s) URL, or data URI.
    Automatically segments multiple album covers in collages/grids/photos (multi_cover=true).
    Searches globally across Spotify Catalog, iTunes, Deezer, MusicBrainz/Cover Art Archive,
    and Metal Archives (without needing the album in the user's library), verifying every candidate
    with perceptual hashing (dHash/vHash/aHash + color grid).
    """
    return vision.identify_cover(
        _optional_c(),
        image_source,
        query_hint=query_hint,
        query_hints=query_hints,
        artist_hint=artist_hint,
        multi_cover=multi_cover,
        max_regions=max_regions,
        include_library=include_library,
        include_spotify_search=include_spotify_search,
        include_itunes=include_itunes,
        include_deezer=include_deezer,
        include_musicbrainz=include_musicbrainz,
        include_metal_archives=include_metal_archives,
        max_candidates=max_candidates,
        top_k=top_k,
    )


@mcp.tool(annotations=READ)
def compare_covers(image_a: str, image_b: str) -> dict[str, Any]:
    """Compare two cover images (paths or URLs) visually using perceptual hashing and color grid similarity."""
    return vision.compare_images(image_a, image_b)


@mcp.tool(annotations=LOCAL)
def generate_dashboard(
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
    """Generate a dynamic SpotPilot listening dashboard as a PNG image (default) from real Spotify API data.
    period: 'recent', '4_weeks' ('short_term'), '6_months' ('medium_term'), 'all_time' ('long_term').
    start_date / end_date: optional YYYY-MM-DD range (filters local history + recently played).
    primary_list: 'albums', 'artists', 'tracks', or 'playlists'.
    chart_style: 'donut' or 'pie'.
    spotlight_type: 'track', 'artist', or 'album'.
    theme: 'violet', 'emerald', 'crimson', or 'amber'.
    output_format: 'png' (default), 'html', or 'both'.
    """
    return dashboard.generate_dashboard(
        _c(),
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
        output_format=output_format,
        out_path=out_path,
        open_browser=open_browser,
    )


# ---------- scriere playlisturi & librarie ----------


@mcp.tool(annotations=WRITE)
def create_playlist(
    name: str,
    description: str = "",
    public: bool = False,
    collaborative: bool = False,
    uris: list[str] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Create a new Spotify playlist (and optionally add initial track URIs/URLs/IDs).
    Requires confirm=true after showing the playlist details and track list to the user.
    """
    return _confirm_guard(
        playlists.create_playlist,
        _c(),
        name=name,
        description=description,
        public=public,
        collaborative=collaborative,
        uris=uris,
        confirm=confirm,
    )


@mcp.tool(annotations=WRITE)
def add_tracks(
    playlist_id: str,
    uris: list[str],
    position: int | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Add tracks/episodes (Spotify URIs, open.spotify.com URLs, or 22-char IDs) to a playlist.
    Requires confirm=true after showing the tracks and target playlist to the user.
    """
    return _confirm_guard(
        playlists.add_tracks,
        _c(),
        playlist_id=playlist_id,
        uris=uris,
        position=position,
        confirm=confirm,
    )


@mcp.tool(annotations=WRITE)
def remove_tracks(
    playlist_id: str,
    uris: list[str],
    snapshot_id: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Remove tracks/episodes from a playlist. Requires confirm=true after user approval."""
    return _confirm_guard(
        playlists.remove_tracks,
        _c(),
        playlist_id=playlist_id,
        uris=uris,
        snapshot_id=snapshot_id,
        confirm=confirm,
    )


@mcp.tool(annotations=WRITE)
def update_playlist(
    playlist_id: str,
    name: str | None = None,
    description: str | None = None,
    public: bool | None = None,
    collaborative: bool | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Update a playlist's name, description, or visibility. Requires confirm=true."""
    return _confirm_guard(
        playlists.update_playlist,
        _c(),
        playlist_id=playlist_id,
        name=name,
        description=description,
        public=public,
        collaborative=collaborative,
        confirm=confirm,
    )


@mcp.tool(annotations=WRITE)
def save_to_library(uris: list[str], confirm: bool = False) -> dict[str, Any]:
    """Save tracks/albums/shows to the user's Spotify library. Requires confirm=true."""
    return _confirm_guard(playlists.save_to_library, _c(), uris=uris, confirm=confirm)


@mcp.tool(annotations=WRITE)
def remove_from_library(uris: list[str], confirm: bool = False) -> dict[str, Any]:
    """Remove tracks/albums/shows from the user's Spotify library. Requires confirm=true."""
    return _confirm_guard(playlists.remove_from_library, _c(), uris=uris, confirm=confirm)


# ---------- resurse & prompturi ----------


@mcp.resource("spotpilot://me")
def resource_me() -> str:
    """Profilul Spotify al utilizatorului conectat."""
    return json.dumps(library.whoami(_c()), ensure_ascii=False, indent=2)


@mcp.resource("spotpilot://playlists")
def resource_playlists() -> str:
    """Playlisturile din contul Spotify conectat."""
    return json.dumps(library.list_playlists(_c(), max_items=50), ensure_ascii=False, indent=2)


@mcp.prompt()
def build_playlist(vibe: str, track_count: int = 20) -> str:
    """Genereaza si propune un playlist nou pe baza gusturilor utilizatorului si a temei cerute."""
    return (
        f"Creeaza un playlist Spotify de ~{track_count} piese pentru vibe-ul: '{vibe}'.\n"
        "1. Verifica intai conexiunea cu `auth_status`.\n"
        "2. Citeste gusturile utilizatorului cu `top_items`, `liked_tracks` si `recently_played`.\n"
        "3. Cauta piese relevante pe Spotify cu `search_spotify`.\n"
        "4. Prezinta numele playlistului, descrierea si lista exacta de piese utilizatorului si cere confirmarea.\n"
        "5. Dupa confirmare explicita, apeleaza `create_playlist(..., confirm=true)`."
    )


@mcp.prompt()
def taste_summary() -> str:
    """Analizeaza libraria si preferintele muzicale ale utilizatorului."""
    return (
        "Analizeaza profilul muzical al utilizatorului:\n"
        "1. Apeleaza `whoami`, `top_items(item_type='artists')`, `top_items(item_type='tracks')`, "
        "`liked_tracks` si `list_playlists`.\n"
        "2. Rezumă genurile dominante, artistii preferati si sugestii de playlisturi noi."
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
