"""Server HTTP fals local pentru simularea Spotify Accounts & Web API (2026) in teste."""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeSpotifyServer:
    def __init__(self) -> None:
        self.access_token = "fake_access_token_123"
        self.refresh_token = "fake_refresh_token_456"
        self.expired_tokens: set[str] = set()
        self.playlists: dict[str, dict[str, Any]] = {
            "pl_1": {
                "id": "pl_1",
                "name": "Night Coding",
                "description": "Synth & focus",
                "public": False,
                "collaborative": False,
                "owner": {"id": "user_stefan", "display_name": "Stefan"},
                "items": {"total": 1},
                "snapshot_id": "snap_1",
                "uri": "spotify:playlist:pl_1",
                "external_urls": {"spotify": "https://open.spotify.com/playlist/pl_1"},
                "_items": [
                    {
                        "added_at": "2026-10-01T10:00:00Z",
                        "item": {
                            "type": "track",
                            "id": "1111111111111111111111",
                            "name": "Midnight City",
                            "artists": [{"id": "art_1", "name": "M83", "uri": "spotify:artist:art_1"}],
                            "album": {"id": "alb_1", "name": "Hurry Up", "release_date": "2011-10-18"},
                            "duration_ms": 243000,
                            "explicit": False,
                            "uri": "spotify:track:1111111111111111111111",
                            "external_urls": {"spotify": "https://open.spotify.com/track/1111111111111111111111"},
                        },
                    }
                ],
            }
        }
        self.saved_library: set[str] = {"spotify:track:1111111111111111111111"}
        self.requests: list[tuple[str, str]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: Any) -> None:
                raw = json.dumps(body).encode("utf-8") if body is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or "0")
                if not length:
                    return {}
                return json.loads(self.rfile.read(length).decode("utf-8"))

            def _check_auth(self) -> bool:
                auth = self.headers.get("Authorization") or ""
                if not auth.startswith("Bearer "):
                    self._send(401, {"error": {"status": 401, "message": "No token"}})
                    return False
                tok = auth[7:].strip()
                if tok in parent.expired_tokens or tok != parent.access_token:
                    self._send(401, {"error": {"status": 401, "message": "Token expired"}})
                    return False
                return True

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                parent.requests.append(("GET", parsed.path))

                if parsed.path.startswith("/v1/") and not self._check_auth():
                    return

                if parsed.path == "/v1/me":
                    return self._send(
                        200,
                        {
                            "id": "user_stefan",
                            "display_name": "Stefan",
                            "email": "stefan@example.com",
                            "country": "RO",
                            "product": "premium",
                            "followers": {"total": 12},
                            "uri": "spotify:user:user_stefan",
                            "external_urls": {"spotify": "https://open.spotify.com/user/user_stefan"},
                        },
                    )
                if parsed.path == "/v1/me/playlists":
                    items = [
                        {k: v for k, v in pl.items() if k != "_items"}
                        for pl in parent.playlists.values()
                    ]
                    return self._send(200, {"items": items, "next": None, "total": len(items)})
                if parsed.path.startswith("/v1/playlists/") and parsed.path.endswith("/items"):
                    pid = parsed.path.split("/")[3]
                    pl = parent.playlists.get(pid)
                    if not pl:
                        return self._send(404, {"error": {"status": 404, "message": "Not found"}})
                    return self._send(200, {"items": pl["_items"], "next": None, "total": len(pl["_items"])})
                if parsed.path.startswith("/v1/playlists/"):
                    pid = parsed.path.split("/")[3]
                    pl = parent.playlists.get(pid)
                    if not pl:
                        return self._send(404, {"error": {"status": 404, "message": "Not found"}})
                    return self._send(200, {k: v for k, v in pl.items() if k != "_items"})
                if parsed.path == "/v1/me/tracks":
                    return self._send(
                        200,
                        {
                            "items": [
                                {
                                    "added_at": "2026-10-05T12:00:00Z",
                                    "track": parent.playlists["pl_1"]["_items"][0]["item"],
                                }
                            ],
                            "next": None,
                        },
                    )
                if parsed.path == "/v1/me/albums":
                    return self._send(
                        200,
                        {
                            "items": [
                                {
                                    "added_at": "2026-10-02T09:00:00Z",
                                    "album": {
                                        "id": "alb_1",
                                        "name": "Hurry Up",
                                        "album_type": "album",
                                        "release_date": "2011-10-18",
                                        "total_tracks": 22,
                                        "artists": [{"name": "M83"}],
                                        "uri": "spotify:album:alb_1",
                                        "external_urls": {"spotify": "https://open.spotify.com/album/alb_1"},
                                    },
                                }
                            ],
                            "next": None,
                        },
                    )
                if parsed.path == "/v1/me/following":
                    return self._send(
                        200,
                        {
                            "artists": {
                                "items": [
                                    {
                                        "id": "art_1",
                                        "name": "M83",
                                        "genres": ["synthpop"],
                                        "followers": {"total": 1000000},
                                        "uri": "spotify:artist:art_1",
                                        "external_urls": {"spotify": "https://open.spotify.com/artist/art_1"},
                                    }
                                ],
                                "next": None,
                                "cursors": {"after": None},
                            }
                        },
                    )
                if parsed.path in ("/v1/me/top/tracks", "/v1/me/top/artists"):
                    if parsed.path.endswith("tracks"):
                        return self._send(200, {"items": [parent.playlists["pl_1"]["_items"][0]["item"]]})
                    return self._send(200, {"items": [{"id": "art_1", "name": "M83", "genres": ["synthpop"], "uri": "spotify:artist:art_1"}]})
                if parsed.path == "/v1/me/player/recently-played":
                    return self._send(
                        200,
                        {
                            "items": [
                                {
                                    "played_at": "2026-12-10T14:00:00Z",
                                    "track": parent.playlists["pl_1"]["_items"][0]["item"],
                                }
                            ]
                        },
                    )
                if parsed.path == "/v1/me/library/contains":
                    uris = (qs.get("uris") or [""])[0].split(",")
                    return self._send(200, [u in parent.saved_library for u in uris if u])
                if parsed.path == "/v1/search":
                    q = (qs.get("q") or [""])[0]
                    return self._send(
                        200,
                        {
                            "tracks": {
                                "items": [
                                    {
                                        "id": "2222222222222222222222",
                                        "name": f"Result for {q}",
                                        "artists": [{"id": "art_2", "name": "Kavinsky"}],
                                        "album": {"id": "alb_2", "name": "OutRun", "release_date": "2013-02-22"},
                                        "duration_ms": 258000,
                                        "explicit": False,
                                        "uri": "spotify:track:2222222222222222222222",
                                        "external_urls": {"spotify": "https://open.spotify.com/track/2222222222222222222222"},
                                    }
                                ]
                            }
                        },
                    )
                self._send(404, {"error": {"status": 404, "message": "Unhandled GET"}})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                parent.requests.append(("POST", parsed.path))
                if parsed.path == "/api/token":
                    length = int(self.headers.get("Content-Length") or "0")
                    form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
                    grant = (form.get("grant_type") or [""])[0]
                    if grant == "authorization_code":
                        if (form.get("code") or [""])[0] != "valid_code":
                            return self._send(400, {"error": "invalid_grant", "error_description": "Bad code"})
                        return self._send(
                            200,
                            {
                                "access_token": parent.access_token,
                                "token_type": "Bearer",
                                "scope": "playlist-modify-private user-library-read",
                                "expires_in": 3600,
                                "refresh_token": parent.refresh_token,
                            },
                        )
                    if grant == "refresh_token":
                        parent.access_token = "refreshed_access_token_789"
                        return self._send(
                            200,
                            {
                                "access_token": parent.access_token,
                                "token_type": "Bearer",
                                "scope": "playlist-modify-private user-library-read",
                                "expires_in": 3600,
                            },
                        )
                    return self._send(400, {"error": "unsupported_grant_type"})

                if not self._check_auth():
                    return
                body = self._read_json()

                if parsed.path == "/v1/me/playlists":
                    pid = f"pl_{len(parent.playlists) + 1}"
                    pl = {
                        "id": pid,
                        "name": body["name"],
                        "description": body.get("description", ""),
                        "public": body.get("public", True),
                        "collaborative": body.get("collaborative", False),
                        "owner": {"id": "user_stefan", "display_name": "Stefan"},
                        "items": {"total": 0},
                        "snapshot_id": "snap_new",
                        "uri": f"spotify:playlist:{pid}",
                        "external_urls": {"spotify": f"https://open.spotify.com/playlist/{pid}"},
                        "_items": [],
                    }
                    parent.playlists[pid] = pl
                    return self._send(201, {k: v for k, v in pl.items() if k != "_items"})

                if parsed.path.startswith("/v1/playlists/") and parsed.path.endswith("/items"):
                    pid = parsed.path.split("/")[3]
                    pl = parent.playlists.get(pid)
                    if not pl:
                        return self._send(404, {"error": {"status": 404, "message": "Not found"}})
                    uris = body.get("uris") or []
                    for u in uris:
                        pl["_items"].append(
                            {
                                "added_at": "2026-12-10T15:00:00Z",
                                "item": {"type": "track", "id": u.split(":")[-1], "name": u, "uri": u, "artists": [], "album": {}},
                            }
                        )
                    pl["items"]["total"] = len(pl["_items"])
                    pl["snapshot_id"] = "snap_added"
                    return self._send(201, {"snapshot_id": "snap_added"})

                self._send(404, {"error": {"status": 404, "message": "Unhandled POST"}})

            def do_PUT(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                parent.requests.append(("PUT", parsed.path))
                if not self._check_auth():
                    return
                if parsed.path == "/v1/me/library":
                    for u in (qs.get("uris") or [""])[0].split(","):
                        if u:
                            parent.saved_library.add(u)
                    return self._send(200, None)
                if parsed.path.startswith("/v1/playlists/"):
                    pid = parsed.path.split("/")[3]
                    pl = parent.playlists.get(pid)
                    if not pl:
                        return self._send(404, {"error": {"status": 404, "message": "Not found"}})
                    body = self._read_json()
                    pl.update({k: v for k, v in body.items() if k in ("name", "description", "public", "collaborative")})
                    return self._send(200, None)
                self._send(404, {"error": {"status": 404, "message": "Unhandled PUT"}})

            def do_DELETE(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                parent.requests.append(("DELETE", parsed.path))
                if not self._check_auth():
                    return
                if parsed.path == "/v1/me/library":
                    for u in (qs.get("uris") or [""])[0].split(","):
                        parent.saved_library.discard(u)
                    return self._send(200, None)
                if parsed.path.startswith("/v1/playlists/") and parsed.path.endswith("/items"):
                    pid = parsed.path.split("/")[3]
                    pl = parent.playlists.get(pid)
                    if not pl:
                        return self._send(404, {"error": {"status": 404, "message": "Not found"}})
                    body = self._read_json()
                    to_remove = {x["uri"] for x in body.get("items", [])}
                    pl["_items"] = [it for it in pl["_items"] if it["item"]["uri"] not in to_remove]
                    pl["items"]["total"] = len(pl["_items"])
                    pl["snapshot_id"] = "snap_removed"
                    return self._send(200, {"snapshot_id": "snap_removed"})
                self._send(404, {"error": {"status": 404, "message": "Unhandled DELETE"}})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    @property
    def api_base_url(self) -> str:
        return f"{self.base_url}/v1"

    def __enter__(self) -> FakeSpotifyServer:
        self.thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
