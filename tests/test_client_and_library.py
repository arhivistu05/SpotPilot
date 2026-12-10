"""Teste pentru SpotifyClient (auto-refresh) si citirea librariei / catalogului."""

from __future__ import annotations

from spotpilot import library
from spotpilot.client import SpotifyClient
from spotpilot.config import TokenData, save_client_settings, save_tokens
from tests.fake_spotify import FakeSpotifyServer


def test_client_auto_refreshes_on_401(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "cid_test")

    with FakeSpotifyServer() as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", srv.api_base_url)
        monkeypatch.setenv("SPOTPILOT_ACCOUNTS_BASE_URL", srv.base_url)
        save_client_settings(client_id="cid_test")
        srv.expired_tokens.add(srv.access_token)
        save_tokens(TokenData(access_token=srv.access_token, refresh_token=srv.refresh_token, source="file"))

        with SpotifyClient() as client:
            me = library.whoami(client)
            assert me["id"] == "user_stefan"
            assert ("POST", "/api/token") in srv.requests


def test_library_and_search_reads(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "cid_test")

    with FakeSpotifyServer() as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", srv.api_base_url)
        monkeypatch.setenv("SPOTPILOT_ACCOUNTS_BASE_URL", srv.base_url)
        tokens = TokenData(access_token=srv.access_token, refresh_token=srv.refresh_token, source="file")

        with SpotifyClient(tokens=tokens) as client:
            pls = library.list_playlists(client)
            assert len(pls) == 1
            assert pls[0]["name"] == "Night Coding"

            pl = library.get_playlist(client, "pl_1")
            assert pl["returned_items"] == 1
            assert pl["items"][0]["name"] == "Midnight City"

            liked = library.liked_tracks(client)
            assert liked[0]["artists"] == ["M83"]

            albums = library.saved_albums(client)
            assert albums[0]["name"] == "Hurry Up"

            artists = library.followed_artists(client)
            assert artists[0]["name"] == "M83"

            top_t = library.top_items(client, item_type="tracks")
            assert top_t[0]["name"] == "Midnight City"

            recent = library.recently_played(client)
            assert recent[0]["played_at"] == "2026-12-10T14:00:00Z"

            chk = library.check_library(client, ["spotify:track:1111111111111111111111", "spotify:track:9999999999999999999999"])
            assert chk[0]["saved"] is True
            assert chk[1]["saved"] is False

            found = library.search(client, "synthwave", types=("track",))
            assert found["tracks"][0]["artists"] == ["Kavinsky"]
