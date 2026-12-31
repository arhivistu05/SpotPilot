"""Teste pentru dashboard-ul dinamic SpotPilot (date, istoric, genuri, randare PNG & HTML)."""

from __future__ import annotations

import io
import json
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from spotpilot import cli, dashboard, mcp_server
from spotpilot.client import SpotifyClient
from spotpilot.config import TokenData, save_client_settings, save_tokens


def _make_cover_bytes(color: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (300, 300), color)
    d = ImageDraw.Draw(img)
    d.ellipse([60, 60, 240, 240], fill=(245, 245, 245))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeDashboardWorld:
    def __init__(self) -> None:
        now = datetime.now(timezone.utc)
        self.cover_bytes = _make_cover_bytes((120, 40, 180))
        self.cur_ts = (now - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
        self.cur_ts2 = (now - timedelta(hours=4)).isoformat().replace("+00:00", "Z")
        self.prev_ts = (now - timedelta(days=9)).isoformat().replace("+00:00", "Z")
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, code: int, obj: Any) -> None:
                self._send(code, json.dumps(obj).encode("utf-8"))

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                base = f"http://{self.headers['Host']}"

                if parsed.path == "/cover.png":
                    return self._send(200, parent.cover_bytes, "image/png")
                if parsed.path == "/v1/me":
                    return self._send_json(200, {"id": "f4n3", "display_name": "./F4N3", "external_urls": {"spotify": "https://open.spotify.com/user/f4n3"}})
                if parsed.path == "/v1/me/player/recently-played":
                    t1 = {
                        "id": "tr_1",
                        "name": "Wake up Dead",
                        "artists": [{"id": "a1", "name": "Megadeth"}],
                        "album": {"id": "al1", "name": "Peace Sells", "images": [{"url": f"{base}/cover.png", "width": 300}]},
                        "duration_ms": 218000,
                        "uri": "spotify:track:tr_1",
                        "external_urls": {"spotify": "https://open.spotify.com/track/tr_1"},
                    }
                    t2 = {
                        "id": "tr_2",
                        "name": "Arise",
                        "artists": [{"id": "a2", "name": "Sepultura"}],
                        "album": {"id": "al2", "name": "Arise", "images": [{"url": f"{base}/cover.png", "width": 300}]},
                        "duration_ms": 198000,
                        "uri": "spotify:track:tr_2",
                        "external_urls": {"spotify": "https://open.spotify.com/track/tr_2"},
                    }
                    return self._send_json(
                        200,
                        {"items": [{"played_at": parent.cur_ts, "track": t1}, {"played_at": parent.cur_ts2, "track": t1}, {"played_at": parent.prev_ts, "track": t2}]},
                    )
                if parsed.path == "/v1/me/top/tracks":
                    return self._send_json(
                        200,
                        {
                            "items": [
                                {
                                    "id": "tr_1",
                                    "name": "Wake up Dead",
                                    "artists": [{"id": "a1", "name": "Megadeth"}],
                                    "album": {"id": "al1", "name": "Peace Sells", "images": [{"url": f"{base}/cover.png", "width": 300}]},
                                    "duration_ms": 218000,
                                    "uri": "spotify:track:tr_1",
                                    "external_urls": {"spotify": "https://open.spotify.com/track/tr_1"},
                                },
                                {
                                    "id": "tr_2",
                                    "name": "Arise",
                                    "artists": [{"id": "a2", "name": "Sepultura"}],
                                    "album": {"id": "al2", "name": "Arise", "images": [{"url": f"{base}/cover.png", "width": 300}]},
                                    "duration_ms": 198000,
                                    "uri": "spotify:track:tr_2",
                                    "external_urls": {"spotify": "https://open.spotify.com/track/tr_2"},
                                },
                            ]
                        },
                    )
                if parsed.path == "/v1/me/top/artists":
                    # Simulam Spotify 2026 Dev Mode fara campul `genres`
                    return self._send_json(
                        200,
                        {
                            "items": [
                                {"id": "a1", "name": "Megadeth", "uri": "spotify:artist:a1"},
                                {"id": "a2", "name": "Sepultura", "uri": "spotify:artist:a2"},
                                {"id": "a3", "name": "Alternosfera", "uri": "spotify:artist:a3"},
                            ]
                        },
                    )
                if parsed.path == "/v1/me/playlists":
                    return self._send_json(
                        200,
                        {
                            "items": [
                                {
                                    "id": "pl_1",
                                    "name": "METALE GRELE",
                                    "owner": {"id": "f4n3", "display_name": "./F4N3"},
                                    "items": {"total": 6677},
                                    "images": [{"url": f"{base}/cover.png", "width": 300}],
                                    "external_urls": {"spotify": "https://open.spotify.com/playlist/pl_1"},
                                }
                            ],
                            "next": None,
                        },
                    )
                if parsed.path == "/itunes":
                    term = (urllib.parse.parse_qs(parsed.query).get("term") or [""])[0].lower()
                    genre = "Rock" if "alterno" in term else "Metal"
                    return self._send_json(200, {"resultCount": 1, "results": [{"primaryGenreName": genre}]})

                self._send_json(404, {"error": "not found"})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    def __enter__(self) -> _FakeDashboardWorld:
        self.thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def test_generate_png_dashboard_and_delta_from_history(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "cid_test")

    with _FakeDashboardWorld() as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", f"{srv.base_url}/v1")
        monkeypatch.setenv("SPOTPILOT_ITUNES_URL", f"{srv.base_url}/itunes")
        save_client_settings(client_id="cid_test")
        save_tokens(TokenData(access_token="tok_ok", refresh_token="ref_ok", source="file"))
        tokens = TokenData(access_token="tok_ok", refresh_token="ref_ok", source="file")

        out_png = tmp_path / "dash.png"
        with SpotifyClient(tokens=tokens) as client:
            res = dashboard.generate_dashboard(
                client,
                period="recent",
                primary_list="albums",
                theme="violet",
                out_path=str(out_png),
            )
            assert res["format"] == "png"
            assert Path(res["png_path"]).is_file()
            assert res["html_path"] is None
            assert res["data"]["kpi"]["play_count"] == 2
            # Avem 2x Megadeth (436s ~ 7 min) vs 1x Sepultura saptamana trecuta (198s ~ 3 min)
            assert res["data"]["kpi"]["delta_pct"] is not None
            assert len(res["data"]["genres"]) >= 2
            assert res["data"]["spotlight"]["title"] == "Wake up Dead"

            img = Image.open(res["png_path"])
            assert img.format == "PNG"
            assert img.size[0] == 1080
            assert img.size[1] > 1000

        # Test CLI (format both) & MCP wrapper
        out_both = tmp_path / "dash_both"
        assert cli.main(["dashboard", "--list", "artists", "--theme", "crimson", "--format", "both", "--out", str(out_both)]) == 0
        assert (tmp_path / "dash_both.png").is_file()
        assert (tmp_path / "dash_both.html").is_file()

        mcp_server._reset_client()
        mcp_res = mcp_server.generate_dashboard(
            period="4_weeks",
            primary_list="playlists",
            show_genres=False,
            out_path=str(tmp_path / "mcp_dash.png"),
        )
        assert Path(mcp_res["png_path"]).is_file()
        assert mcp_res["data"]["primary_section"]["kind"] == "playlists"

        # Test dashboard saptamanal cu pie chart, daily bar chart si fara user footer
        assert cli.main([
            "dashboard",
            "--start-date", "2026-12-21",
            "--end-date", "2026-12-27",
            "--chart-style", "pie",
            "--daily-chart",
            "--no-spotlight",
            "--no-user-footer",
            "--out", str(tmp_path / "dash_week.png"),
        ]) == 0
        assert (tmp_path / "dash_week.png").is_file()
