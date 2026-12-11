<<<<<<< HEAD
# Spotpilot: Spotify MCP Server, CLI & Plugin

Client Python, CLI (JSON), server MCP și plugin multi-agent pentru Spotify — compatibil cu **Antigravity**, **Claude Code**, **Codex** și **opencode** (inspirat de arhitectura [ase-moodle-mcp](https://github.com/FiredMosquito831/ase-moodle-mcp)).

## Ce poate face

- **Conectare prin browser (OAuth 2.0 PKCE):** `spotpilot login` / `spotify_login` sau `/spotpilot-connect` pornește un server local de callback pe `http://127.0.0.1:8888/callback` și deschide browserul pentru autorizare Spotify (fără `client_secret`). Tokenurile sunt salvate în Credential Manager / Keyring (și nu sunt afișate niciodată).
- **Deconectare curată (`disconnect`):** `spotpilot disconnect` / `spotify_disconnect` sau `/spotpilot-disconnect` șterge tokenurile locale (și opțional profilul izolat de browser cu `--forget-browser`).
- **Citește librăria utilizatorului:** playlisturi (`list_playlists`, `get_playlist`), piese apreciate (`liked_tracks`), albume salvate (`saved_albums`), artiști urmăriți (`followed_artists`), top piese & artiști (`top_items`), ascultate recent (`recently_played`), verificare librărie (`check_library`).
- **Citește catalogul Spotify:** căutare (`search_spotify`), detalii piesă/album/artist (`get_track`, `get_album`, `get_artist`).
- **Creează și actualizează playlisturi (cu confirmare explicită):** `create_playlist`, `add_tracks`, `remove_tracks`, `update_playlist`, `save_to_library`, `remove_from_library` (aliniat cu rutele Spotify Web API 2026: `POST /me/playlists`, `/playlists/{id}/items`, `/me/library`).

## Configurare Spotify Developer App (o singură dată)

1. Deschide [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) și creează o aplicație (necesită cont Spotify Premium conform politicii Spotify din 2026).
2. La **Redirect URIs**, adaugă:
   ```text
   http://127.0.0.1:8888/callback
   ```
   > **Important:** Spotify interzice `localhost` în Redirect URI; folosește explicit `127.0.0.1`.
3. Copiază **Client ID** (nu ai nevoie de Client Secret pentru PKCE).

## Instalare & Conectare

Cu `uv` / `pipx` / `pip`:

```bash
pip install -e .
spotpilot login --client-id <CLIENT_ID>
spotpilot install
spotpilot doctor
```

Sau din folderul local cu `uv`:

```bash
uv run spotpilot login --client-id <CLIENT_ID>
uv run spotpilot auth-status
```

## Comenzi CLI

| Comandă | Ce face |
|---|---|
| `spotpilot login` / `connect` | Conectare Spotify prin browser (OAuth 2.0 PKCE) |
| `spotpilot disconnect` / `logout` | Deconectare și ștergere tokenuri (`--forget-browser` pentru profilul Playwright) |
| `spotpilot auth-status` | Verifică sesiunea activă fără a afișa tokenul |
| `spotpilot whoami` | Profilul Spotify conectat |
| `spotpilot playlists` | Listează playlisturile utilizatorului |
| `spotpilot playlist <id>` | Detalii și piese dintr-un playlist |
| `spotpilot liked` | Piesele apreciate (Liked Songs) |
| `spotpilot albums` / `artists` | Albumele salvate / artiștii urmăriți |
| `spotpilot top --type tracks` | Top piese sau artiști (`short_term`, `medium_term`, `long_term`) |
| `spotpilot recent` | Piese ascultate recent |
| `spotpilot search "<query>"` | Caută piese, albume, artiști, playlisturi pe Spotify |
| `spotpilot create-playlist "<nume>" --uris ... --yes` | Creează un playlist și adaugă piese |
| `spotpilot add-tracks <playlist_id> <uris...> --yes` | Adaugă piese într-un playlist |
| `spotpilot remove-tracks <playlist_id> <uris...> --yes` | Șterge piese dintr-un playlist |
| `spotpilot install` / `uninstall` / `doctor` | Instalează/verifică pluginul și serverul MCP în Antigravity, Claude Code, Codex, opencode |

## Slash commands (în plugin)

- `/spotpilot-connect` — verifică statusul și conectează contul Spotify prin browser
- `/spotpilot-disconnect` — deconectează contul Spotify și curăță tokenurile locale
- `/spotpilot-status` — afișează contul conectat, scopes și sursa tokenului
- `/spotpilot-library` — rezumă librăria muzicală a utilizatorului
- `/spotpilot-search` — caută pe Spotify
- `/spotpilot-playlist` — creează un playlist pe baza gusturilor și a căutărilor (cu confirmare)
=======
# SpotPilot
SpotPilot is an AI-powered Spotify MCP server designed to bring music discovery and management closer to your AI assistant.
>>>>>>> a42adc3c8bb239ff68d5b4418becab08a3fcf2be
