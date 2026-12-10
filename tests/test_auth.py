"""Teste pentru PKCE auth, browser callback, configuratie si disconnect."""

from __future__ import annotations

import base64
import hashlib
import socket
import threading
import time
import urllib.parse
import urllib.request

import pytest

from spotpilot import auth, config
from tests.fake_spotify import FakeSpotifyServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_pkce_pair_and_redirect_validation() -> None:
    verifier, challenge = auth.generate_pkce_pair()
    assert len(verifier) >= 43
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    assert challenge == expected

    with pytest.raises(auth.AuthError, match="localhost"):
        auth.validate_redirect_uri("http://localhost:8888/callback")

    parsed = auth.validate_redirect_uri("http://127.0.0.1:8888/callback")
    assert parsed.hostname == "127.0.0.1"
    assert parsed.port == 8888


def test_browser_oauth_pkce_login_and_disconnect(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "spotpilot_home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "test_client_id_123")

    with FakeSpotifyServer() as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", srv.api_base_url)
        monkeypatch.setenv("SPOTPILOT_ACCOUNTS_BASE_URL", srv.base_url)
        port = _free_port()
        redirect_uri = f"http://127.0.0.1:{port}/callback"

        def fake_browser_open(url: str) -> bool:
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            assert qs["client_id"] == ["test_client_id_123"]
            assert qs["code_challenge_method"] == ["S256"]
            state = qs["state"][0]
            cb = f"{redirect_uri}?code=valid_code&state={urllib.parse.quote(state)}"

            def hit() -> None:
                time.sleep(0.05)
                urllib.request.urlopen(cb, timeout=5).read()

            threading.Thread(target=hit, daemon=True).start()
            return True

        monkeypatch.setattr(auth.webbrowser, "open", fake_browser_open)

        res = auth.authenticate(method="auto", redirect_uri=redirect_uri, timeout_s=10)
        assert res["logged_in"] is True
        assert res["user"] == "Stefan"
        assert res["product"] == "premium"
        assert "access_token" not in res
        assert "refresh_token" not in res

        st = auth.status()
        assert st["logged_in"] is True
        assert st["user_id"] == "user_stefan"
        assert "access_token" not in st

        # Cream un profil de browser fictiv ca sa testam si --forget-browser
        profile = config.browser_profile_dir()
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "Cookies").write_text("dummy", encoding="utf-8")

        disc = auth.disconnect(forget_browser=True)
        assert disc["disconnected"] is True
        assert disc["browser_profile_removed"] is True
        assert not profile.exists()

        st_after = auth.status()
        assert st_after["logged_in"] is False


def test_parse_callback_input_rejects_bad_state() -> None:
    with pytest.raises(auth.AuthError, match="state"):
        auth.parse_callback_input("http://127.0.0.1:8888/callback?code=abc&state=wrong", expected_state="right")
    assert auth.parse_callback_input("http://127.0.0.1:8888/callback?code=abc&state=ok", expected_state="ok") == "abc"
