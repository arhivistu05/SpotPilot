<p align="center">
  <img src="Spotpilot Aviation Music Emblem.png" alt="SpotPilot Logo" width="500">
</p>

### Spotify MCP Server, CLI & Multi-Agent Plugin

**Your music. Your journey.**

SpotPilot is an AI-powered Spotify integration that brings music discovery, library management, and playlist control directly to your AI assistant.

It provides a Python client, a command-line interface (CLI), an MCP server, and a multi-agent plugin compatible with **Antigravity, Claude Code, Codex, and opencode**.

## ✨ Features

- 🔐 **Browser-Based Authentication (OAuth 2.0 PKCE):** Connect your Spotify account using `spotpilot login`, `spotify_login`, or `/spotpilot-connect`. A local callback server starts at `http://127.0.0.1:8888/callback` and opens your browser for authorization. No Client Secret is required.
- 🛡️ **Secure Credential Storage:** Access and refresh tokens are stored securely using the operating system's Credential Manager or Keyring. Tokens are never exposed in command output.
- 🔌 **Clean Account Disconnection:** Use `spotpilot disconnect`, `spotify_disconnect`, or `/spotpilot-disconnect` to remove locally stored credentials. Optionally remove the isolated browser profile using `--forget-browser`.
- 🎵 **Personal Music Library:** Browse playlists (`list_playlists`, `get_playlist`), liked tracks (`liked_tracks`), saved albums (`saved_albums`), followed artists (`followed_artists`), top tracks and artists (`top_items`), recently played tracks (`recently_played`), and library information (`check_library`).
- 🔎 **Spotify Catalog Search:** Search for tracks, albums, artists, and playlists using `search_spotify`. Retrieve detailed information through `get_track`, `get_album`, and `get_artist`.
- 📝 **Playlist Management:** Create and update playlists, add or remove tracks, and manage saved content using `create_playlist`, `add_tracks`, `remove_tracks`, `update_playlist`, `save_to_library`, and `remove_from_library`.
- 🤖 **Multi-Agent Integration:** Use SpotPilot through supported AI coding assistants and their MCP integrations.
- ⚡ **Confirmation-Based Actions:** Playlist modifications and other supported write operations require explicit confirmation before execution.

### 🆕 What's New

SpotPilot can now turn your listening activity into **PNG or HTML dashboards** with your top albums, artists, tracks, or playlists, genre charts, and daily minutes (`spotpilot dashboard`). It keeps a **local listening history** (`spotpilot sync`), with optional background sync on Windows, and can **import your official Spotify data export** (`spotpilot import-history`). It also **recognizes albums from cover images** (`spotpilot identify-cover`), **compares two covers** (`spotpilot compare-covers`), and shows the **track currently playing** (`spotpilot now-playing`).

## 🛠️ Spotify Developer App Setup

A Spotify Developer application is required to authenticate SpotPilot.

1. Visit the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Create a new application, following Spotify's current developer access requirements.
3. Navigate to **Settings → Redirect URIs** and add:

   ```text
   http://127.0.0.1:8888/callback
   ```

   > ⚠️ **Important:** Use `127.0.0.1` instead of `localhost` for the redirect URI.

4. Copy your **Client ID**. A Client Secret is not required when using OAuth 2.0 PKCE.

## 📦 Installation & Authentication

Install SpotPilot using `pip`, `pipx`, or `uv`.

### Using pip

```bash
pip install -e .
```

### Using uv

```bash
uv run spotpilot login --client-id <CLIENT_ID>
```

### Connect your Spotify account

```bash
spotpilot login --client-id <CLIENT_ID>
```

After authentication, install the integrations and run the diagnostic check:

```bash
spotpilot install
spotpilot doctor
```

To verify your authentication status:

```bash
spotpilot auth-status
```

## 💻 CLI Commands

| Command | Description |
|---|---|
| `spotpilot login` / `connect` | Connect to Spotify through browser-based OAuth 2.0 PKCE. |
| `spotpilot disconnect` / `logout` | Disconnect your account and remove local credentials. |
| `spotpilot auth-status` | Check authentication status without exposing tokens. |
| `spotpilot whoami` | Display the connected Spotify profile. |
| `spotpilot playlists` | List your Spotify playlists. |
| `spotpilot playlist <id>` | Display playlist details and tracks. |
| `spotpilot liked` | List your liked songs. |
| `spotpilot albums` / `artists` | List saved albums and followed artists. |
| `spotpilot top --type tracks` | Retrieve your top tracks or artists. |
| `spotpilot recent` | Display recently played tracks. |
| `spotpilot search "<query>"` | Search Spotify for tracks, albums, artists, and playlists. |
| `spotpilot create-playlist "<name>" --uris ... --yes` | Create a playlist and add tracks. |
| `spotpilot add-tracks <playlist_id> <uris...> --yes` | Add tracks to an existing playlist. |
| `spotpilot remove-tracks <playlist_id> <uris...> --yes` | Remove tracks from a playlist. |
| `spotpilot install` | Install integrations and MCP server configurations. |
| `spotpilot uninstall` | Remove installed integrations. |
| `spotpilot doctor` | Diagnose installation and configuration issues. |
| `spotpilot now-playing` | Display the track currently playing. |
| `spotpilot identify-cover <path_or_url>` | Identify one or more albums from a cover image. |
| `spotpilot compare-covers <image_a> <image_b>` | Compare two cover images visually. |
| `spotpilot dashboard` | Generate a listening dashboard as PNG, HTML, or both. |
| `spotpilot sync` | Save recent plays to the local listening history. |
| `spotpilot sync-install --interval 30` | Sync automatically in the background (Windows Task Scheduler). |
| `spotpilot sync-status` / `sync-uninstall` | Check or remove the background sync task. |
| `spotpilot import-history <path>` | Import a Spotify data export (ZIP, folder, or JSON). |

## 🤖 Plugin Slash Commands

SpotPilot provides dedicated slash commands for supported AI assistant environments.

| Command | Description |
|---|---|
| `/spotpilot-connect` | Check authentication status and connect your Spotify account. |
| `/spotpilot-disconnect` | Disconnect your Spotify account and remove local credentials. |
| `/spotpilot-status` | Display the connected account, granted scopes, and token source. |
| `/spotpilot-library` | Generate an overview of your personal music library. |
| `/spotpilot-search` | Search the Spotify catalog. |
| `/spotpilot-playlist` | Create a playlist based on your musical preferences and search results, with explicit confirmation. |
| `/spotpilot-cover` | Identify albums from a picture of their covers. |
| `/spotpilot-dashboard` | Generate a PNG dashboard from your Spotify data. |

## 🎶 Built for Music Discovery

Whether you want to explore new artists, organize your favorite albums, create personalized playlists, or control playback, SpotPilot connects your Spotify experience with the capabilities of AI assistants.

**Discover music. Manage your library. Take control of your listening experience.**

---

### 💚 SpotPilot — Your Music. Your Journey.
