---
name: spotpilot
description: Control Spotify via Spotpilot: connect/disconnect via browser OAuth PKCE, read the user's library (liked tracks, playlists, top tracks/artists, saved albums, recently played), search Spotify, and create or update playlists. Triggers include Spotify, Spotpilot, playlist, muzica, piese, melodii, connect spotify, disconnect spotify, liked songs.
---

# Spotpilot (Spotify MCP & CLI)

Talk to the user's Spotify account through the `spotpilot` MCP server or the `spotpilot` CLI (JSON output). Both share the same OAuth 2.0 PKCE tokens stored securely in Windows Credential Manager / Keyring (`~/.spotpilot/`). If `spotpilot` is not on PATH, run via `npx spotpilot-mcp <command>`.

## Setup & Browser Connection

1. Run `auth_status` (MCP) or `spotpilot auth-status`.
2. If `logged_in` is false:
   - Check `client_id_configured`. If false, tell the user to set `SPOTPILOT_CLIENT_ID` (from https://developer.spotify.com/dashboard with Redirect URI `http://127.0.0.1:8888/callback` — note that Spotify forbids `localhost`, so `127.0.0.1` is required) or pass `client_id` to `spotify_login`.
   - Call `spotify_login(method="auto")` (or CLI `spotpilot login`). This starts a local callback server on `127.0.0.1` and opens the browser so the user can approve access in Spotify. Tell the user to complete login in the browser window that opens.
   - If the user wants an isolated browser profile, use `method="playwright"`. If headless/remote, use `method="manual"`.
3. To log out or switch accounts, call `spotify_disconnect` (CLI `spotpilot disconnect` / `spotpilot logout`). Use `forget_browser=true` (`--forget-browser`) to also clear `~/.spotpilot/browser-profile`.
4. Never print or log access tokens or refresh tokens.

## Confirmation Rule

- **Reads** run whenever the user asks: `auth_status`, `whoami`, `list_playlists`, `get_playlist`, `liked_tracks`, `saved_albums`, `followed_artists`, `top_items`, `recently_played`, `check_library`, `search_spotify`, `get_track`, `get_album`, `get_artist`, `identify_cover`, `compare_covers`.
- **Writes** modify the user's Spotify account: `create_playlist`, `add_tracks`, `remove_tracks`, `update_playlist`, `save_to_library`, `remove_from_library`.
  - Each write tool requires `confirm=true` (CLI: `--yes`).
  - Before calling with `confirm=true`, show the user the exact playlist name/target and the exact list of tracks/changes, and wait for explicit approval in this conversation.
  - A write without confirmation returns `needs_confirmation` (CLI exit code 2).

## Playlist Creation Workflow

1. Read the user's musical context if helpful: `top_items(item_type="artists")`, `top_items(item_type="tracks")`, `liked_tracks(max_items=30)`, `recently_played(limit=20)`, and `list_playlists()`.
2. Search Spotify catalog using `search_spotify(query, types=["track"])` to resolve real Spotify URIs (`spotify:track:...`). Never invent track IDs or URIs.
3. Present the proposed playlist name, description, visibility (`public=false` by default unless asked otherwise), and tracklist (`Artist — Title`) to the user.
4. After explicit confirmation, call `create_playlist(name=..., description=..., public=..., uris=[...], confirm=true)`.

## Album Cover Recognition Workflow

1. When the user attaches an image with one or multiple album covers (grid, collage, or photo of multiple vinyls/CDs), extract any visible clues/artist/album names for each visible album and pass them via `query_hints=[...]` (or `query_hint="..."`) to `identify_cover(image_source=...)`.
2. `identify_cover` automatically segments multiple album regions (`regions_detected`, `regions[]`), computes perceptual hashes (`dHash`/`vHash`/`aHash` + color grid), and searches across the open internet (**Spotify Catalog**, **iTunes**, **Deezer**, **MusicBrainz/Cover Art Archive**, and **Metal Archives** when not Cloudflare-gated) — without needing the album to be in the user's library (`include_library=false` by default).
3. To verify a specific track/album cover directly, call `compare_covers(image_a, image_b)`.

## Available Slash Commands

- `/spotpilot-connect`: Check status and connect to Spotify via browser.
- `/spotpilot-disconnect`: Disconnect Spotify and clear local tokens.
- `/spotpilot-status`: Show current connected account, scopes, and token storage.
- `/spotpilot-library`: Summarize the user's Spotify library (playlists, liked songs, top items, recent plays).
- `/spotpilot-search`: Search tracks, albums, artists, or playlists on Spotify.
- `/spotpilot-cover`: Identify an album from an attached cover image and find it on Spotify / internet.
- `/spotpilot-dashboard`: Generate a dynamic PNG listening dashboard from real Spotify API data.
- `/spotpilot-playlist`: Curate and create a playlist from the user's taste and Spotify catalog.
