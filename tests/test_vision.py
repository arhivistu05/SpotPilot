"""Teste pentru image recognition multi-album si multi-sursa (`spotpilot.vision`)."""

from __future__ import annotations

import io
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from spotpilot import cli, mcp_server, vision
from spotpilot.client import SpotifyClient
from spotpilot.config import TokenData, save_client_settings, save_tokens


def _make_cover_a(size: int = 300) -> Image.Image:
    """Coperta A: cer albastru + cerc rosu + bara galbena."""
    img = Image.new("RGB", (size, size), (15, 20, 40))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, size, size // 2], fill=(25, 35, 85))
    draw.ellipse([size // 4, size // 4, 3 * size // 4, 3 * size // 4], fill=(220, 45, 55))
    draw.rectangle([size // 6, int(size * 0.72), int(size * 0.83), int(size * 0.85)], fill=(245, 220, 70))
    return img


def _make_cover_b(size: int = 300) -> Image.Image:
    """Coperta B: fundal alb/verde cu dungi verticale."""
    img = Image.new("RGB", (size, size), (240, 245, 235))
    draw = ImageDraw.Draw(img)
    for x in range(0, size, size // 5):
        draw.rectangle([x, 0, x + size // 10, size], fill=(20, 120, 70))
    return img


def _make_cover_c(size: int = 300) -> Image.Image:
    """Coperta C: fundal portocaliu cu cruce alba si colturi negre."""
    img = Image.new("RGB", (size, size), (235, 110, 25))
    draw = ImageDraw.Draw(img)
    draw.rectangle([size // 2 - 22, 20, size // 2 + 22, size - 20], fill=(250, 250, 250))
    draw.rectangle([20, size // 2 - 22, size - 20, size // 2 + 22], fill=(250, 250, 250))
    draw.rectangle([0, 0, 60, 60], fill=(15, 15, 15))
    draw.rectangle([size - 60, size - 60, size, size], fill=(15, 15, 15))
    return img


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeInternetWorld:
    def __init__(self, *, cloudflare_ma: bool = False) -> None:
        self.cloudflare_ma = cloudflare_ma
        self.cover_a = _png_bytes(_make_cover_a(300))
        self.cover_b = _png_bytes(_make_cover_b(300))
        self.cover_c = _png_bytes(_make_cover_c(300))
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, code: int, obj: Any) -> None:
                self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                base = f"http://{self.headers['Host']}"

                if parsed.path == "/img/a.png":
                    return self._send(200, parent.cover_a, "image/png")
                if parsed.path == "/img/b.png":
                    return self._send(200, parent.cover_b, "image/png")
                if parsed.path == "/img/c.png":
                    return self._send(200, parent.cover_c, "image/png")

                # Spotify empty library (to prove we don't depend on user library!) + search
                if parsed.path in ("/v1/me/albums", "/v1/me/tracks", "/v1/me/top/tracks"):
                    return self._send_json(200, {"items": [], "next": None})
                if parsed.path == "/v1/search":
                    q = (qs.get("q") or [""])[0].lower()
                    albums = []
                    if "crimson" in q:
                        albums.append({
                            "id": "sp_a",
                            "name": "Crimson Orbit",
                            "album_type": "album",
                            "release_date": "2024-05-10",
                            "artists": [{"name": "Solaris"}],
                            "images": [{"url": f"{base}/img/a.png", "width": 300}],
                            "uri": "spotify:album:sp_a",
                            "external_urls": {"spotify": "https://open.spotify.com/album/sp_a"},
                        })
                    return self._send_json(200, {"albums": {"items": albums}, "tracks": {"items": []}})

                # iTunes mock
                if parsed.path == "/itunes":
                    term = (qs.get("term") or [""])[0].lower()
                    results = []
                    if "veridian" in term:
                        results.append({
                            "collectionId": 701,
                            "collectionName": "Veridian Stripes",
                            "artistName": "Forest Echo",
                            "releaseDate": "2022-09-01T00:00:00Z",
                            "primaryGenreName": "Metal",
                            "artworkUrl100": f"{base}/img/b.png",
                            "collectionViewUrl": "https://music.apple.com/album/701",
                        })
                    return self._send_json(200, {"resultCount": len(results), "results": results})

                # Deezer mock
                if parsed.path == "/deezer":
                    q = (qs.get("q") or [""])[0].lower()
                    data = []
                    if "crimson" in q:
                        data.append({
                            "id": 801,
                            "title": "Crimson Orbit",
                            "artist": {"name": "Solaris"},
                            "cover_medium": f"{base}/img/a.png",
                            "link": "https://www.deezer.com/album/801",
                            "record_type": "album",
                        })
                    return self._send_json(200, {"data": data})

                # MusicBrainz + Cover Art Archive mock
                if parsed.path == "/mb/release-group":
                    return self._send_json(200, {"release-groups": []})

                # Metal Archives mock
                if parsed.path == "/ma/search/ajax-album-search/":
                    if parent.cloudflare_ma:
                        return self._send(
                            403,
                            b"<html><script src='https://challenges.cloudflare.com/turnstile'></script></html>",
                            "text/html",
                        )
                    q = (qs.get("query") or [""])[0].lower()
                    rows = []
                    if "solar cross" in q:
                        rows.append([
                            '<a href="https://www.metal-archives.com/bands/Iron_Pact/1">Iron Pact</a>',
                            f'<a href="{base}/ma/albums/Iron_Pact/Solar_Cross/99">Solar Cross</a>',
                            "Full-length",
                            "1994",
                        ])
                    return self._send_json(200, {"aaData": rows})

                if parsed.path == "/ma/albums/Iron_Pact/Solar_Cross/99":
                    return self._send(
                        200,
                        f'<html><a id="cover" href="{base}/img/c.png">cover</a></html>'.encode("utf-8"),
                        "text/html",
                    )

                self._send_json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path == "/ollama/api/chat":
                    return self._send_json(
                        200,
                        {
                            "message": {
                                "content": json.dumps({
                                    "albums": [
                                        {"artist": "Solaris", "album": "Crimson Orbit"},
                                        {"artist": "Forest Echo", "album": "Veridian Stripes"},
                                        {"artist": "Iron Pact", "album": "Solar Cross"},
                                    ]
                                })
                            }
                        },
                    )
                self._send_json(404, {"error": "not found"})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    def __enter__(self) -> _FakeInternetWorld:
        self.thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def test_perceptual_compare_handles_resize_and_center_crop(tmp_path: Path) -> None:
    path_a = tmp_path / "a.png"
    _make_cover_a(300).save(path_a)

    canvas = Image.new("RGB", (600, 300), (10, 10, 10))
    canvas.paste(_make_cover_a(300), (150, 0))
    path_screenshot = tmp_path / "screenshot.jpg"
    canvas.save(path_screenshot, format="JPEG", quality=82)

    path_b = tmp_path / "b.png"
    _make_cover_b(300).save(path_b)

    same_res = vision.compare_images(str(path_a), str(path_screenshot))
    assert same_res["similarity"] >= 0.88
    assert same_res["match_level"] == "exact"

    diff_res = vision.compare_images(str(path_a), str(path_b))
    assert diff_res["similarity"] < 0.65
    assert diff_res["match_level"] == "weak"


def test_multi_album_collage_and_salient_segmentation() -> None:
    # 1. Colaj 3 coperte pe un rand cu bordura neagra (Topster style)
    collage = Image.new("RGB", (980, 340), (12, 12, 12))
    collage.paste(_make_cover_a(280), (20, 30))
    collage.paste(_make_cover_b(280), (350, 30))
    collage.paste(_make_cover_c(280), (680, 30))
    regions = vision.detect_cover_regions(collage)
    assert len(regions) == 3

    # 2. Layout decalat (nu pe grila perfecta) pe fundal neutru -> detectat prin componente conexe
    scattered = Image.new("RGB", (800, 500), (215, 210, 200))
    scattered.paste(_make_cover_a(200), (50, 40))
    scattered.paste(_make_cover_c(200), (480, 220))
    salient = vision.detect_cover_regions(scattered)
    assert len(salient) == 2


def test_identify_multi_album_across_spotify_itunes_and_metal_archives(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPOTPILOT_DISABLE_KEYRING", "1")
    monkeypatch.setenv("SPOTPILOT_CLIENT_ID", "cid_test")

    collage = Image.new("RGB", (980, 340), (12, 12, 12))
    collage.paste(_make_cover_a(280), (20, 30))
    collage.paste(_make_cover_b(280), (350, 30))
    collage.paste(_make_cover_c(280), (680, 30))
    collage_path = tmp_path / "collage.png"
    collage.save(collage_path)

    with _FakeInternetWorld(cloudflare_ma=False) as srv:
        monkeypatch.setenv("SPOTPILOT_API_BASE_URL", f"{srv.base_url}/v1")
        monkeypatch.setenv("SPOTPILOT_ITUNES_URL", f"{srv.base_url}/itunes")
        monkeypatch.setenv("SPOTPILOT_DEEZER_URL", f"{srv.base_url}/deezer")
        monkeypatch.setenv("SPOTPILOT_MUSICBRAINZ_URL", f"{srv.base_url}/mb")
        monkeypatch.setenv("SPOTPILOT_METAL_ARCHIVES_URL", f"{srv.base_url}/ma")

        save_client_settings(client_id="cid_test")
        save_tokens(TokenData(access_token="tok_ok", refresh_token="ref_ok", source="file"))
        tokens = TokenData(access_token="tok_ok", refresh_token="ref_ok", source="file")

        with SpotifyClient(tokens=tokens) as client:
            # Hinturile sunt intentionat in alta ordine decat copertele din imagine!
            res = vision.identify_cover(
                client,
                str(collage_path),
                query_hints=["Iron Pact Solar Cross", "Forest Echo Veridian Stripes", "Solaris Crimson Orbit"],
            )
            assert res["mode"] == "multi"
            assert res["regions_detected"] == 3
            assert res["status"] == "matched"
            assert res["source_status"]["metal_archives"] == "ok"
            assert res["source_status"]["itunes"] == "ok"

            found_names = [r["best_match"]["album_name"] for r in res["regions"]]
            assert found_names == ["Crimson Orbit", "Veridian Stripes", "Solar Cross"]
            assert res["regions"][1]["best_match"]["source"] == "itunes"
            assert res["regions"][2]["best_match"]["source"] == "metal_archives"

        # Test cu Ollama Vision multi-album + CLI
        monkeypatch.setenv("OLLAMA_HOST", f"{srv.base_url}/ollama")
        monkeypatch.setenv("SPOTPILOT_VISION_MODEL", "llama3.2-vision")
        mcp_server._reset_client()
        assert cli.main(["identify-cover", str(collage_path)]) == 0
        mcp_res = mcp_server.identify_cover(str(collage_path))
        assert mcp_res["regions_detected"] == 3
        assert [r["best_match"]["album_name"] for r in mcp_res["regions"]] == [
            "Crimson Orbit",
            "Veridian Stripes",
            "Solar Cross",
        ]


def test_metal_archives_cloudflare_reported_cleanly(tmp_path: Path, monkeypatch) -> None:
    single = tmp_path / "b.png"
    _make_cover_b(240).save(single)

    with _FakeInternetWorld(cloudflare_ma=True) as srv:
        monkeypatch.setenv("SPOTPILOT_ITUNES_URL", f"{srv.base_url}/itunes")
        monkeypatch.setenv("SPOTPILOT_DEEZER_URL", f"{srv.base_url}/deezer")
        monkeypatch.setenv("SPOTPILOT_MUSICBRAINZ_URL", f"{srv.base_url}/mb")
        monkeypatch.setenv("SPOTPILOT_METAL_ARCHIVES_URL", f"{srv.base_url}/ma")

        res = vision.identify_cover(
            None,
            str(single),
            query_hint="Forest Echo Veridian Stripes",
            include_library=False,
            include_spotify_search=False,
        )
        assert res["status"] == "matched"
        assert res["source_status"]["metal_archives"] == "blocked_by_cloudflare"
        assert res["regions"][0]["best_match"]["source"] == "itunes"
