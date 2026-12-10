"""Teste pentru scrierea playlisturilor (confirm gate), CLI si serverul MCP."""

from __future__ import annotations

import pytest

from spotpilot import cli, mcp_server, playlists
from spotpilot.client import SpotifyClient
from spotpilot.config import TokenData, save_client_settings, save_tokens
from tests.fake_spotify import FakeSpotifyServer


def test_playlist_confirmation_gate_and_crud(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "cid_test")

    with FakeSpotifyServer() as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", srv.api_base_url)
        monkeypatch.setenv("SPOTPILOT_ACCOUNTS_BASE_URL", srv.base_url)
        tokens = TokenData(access_token=srv.access_token, refresh_token=srv.refresh_token, source="file")

        with SpotifyClient(tokens=tokens) as client:
            with pytest.raises(playlists.NeedsConfirmationError):
                playlists.create_playlist(
                    client,
                    name="Evening Drive",
                    uris=["https://open.spotify.com/track/2222222222222222222222?si=abc"],
                    confirm=False,
                )

            created = playlists.create_playlist(
                client,
                name="Evening Drive",
                description="Outrun vibes",
                public=False,
                uris=["https://open.spotify.com/track/2222222222222222222222?si=abc"],
                confirm=True,
            )
            assert created["name"] == "Evening Drive"
            assert created["added_count"] == 1
            pid = created["id"]

            removed = playlists.remove_tracks(
                client,
                playlist_id=pid,
                uris=["2222222222222222222222"],
                confirm=True,
            )
            assert removed["removed_count"] == 1

            saved = playlists.save_to_library(client, uris=["spotify:track:2222222222222222222222"], confirm=True)
            assert saved["saved"] is True
            assert "spotify:track:2222222222222222222222" in srv.saved_library


def test_cli_exit_codes_and_mcp_tools(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "cid_test")

    with FakeSpotifyServer() as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", srv.api_base_url)
        monkeypatch.setenv("SPOTPILOT_ACCOUNTS_BASE_URL", srv.base_url)
        save_client_settings(client_id="cid_test")
        save_tokens(TokenData(access_token=srv.access_token, refresh_token=srv.refresh_token, source="file"))

        # CLI fara --yes returneaza exit code 2
        assert cli.main(["create-playlist", "Test PL"]) == 2
        assert cli.main(["create-playlist", "Test PL", "--yes"]) == 0
        assert cli.main(["disconnect"]) == 0
        assert cli.main(["auth-status"]) == 0

        # MCP server tool wrappers (in-process)
        save_tokens(TokenData(access_token=srv.access_token, refresh_token=srv.refresh_token, source="file"))
        mcp_server._reset_client()
        guard = mcp_server.create_playlist(name="MCP Mix", confirm=False)
        assert guard["needs_confirmation"] is True
        ok = mcp_server.create_playlist(name="MCP Mix", uris=["spotify:track:2222222222222222222222"], confirm=True)
        assert ok["name"] == "MCP Mix"
        disc = mcp_server.spotify_disconnect()
        assert disc["disconnected"] is True
