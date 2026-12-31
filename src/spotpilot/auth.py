"""Autentificare Spotify OAuth 2.0 PKCE prin browser + disconnect/logout.

Fluxul implicit (`method='auto'`):
1. Porneste un server HTTP local temporar pe `http://127.0.0.1:<port>/callback` (loopback IP).
2. Deschide browserul implicit (Edge/Chrome/etc.) catre `https://accounts.spotify.com/authorize`
   cu PKCE `code_challenge` (fara client_secret).
3. Dupa aprobarea in browser, serverul local prinde `?code=...&state=...`, schimba codul
   pentru `access_token` + `refresh_token`, verifica profilul prin `GET /v1/me` si salveaza
   tokenurile in Credential Manager / Keyring.

Metode alternative:
- `method='playwright'`: deschide un browser izolat in `~/.spotpilot/browser-profile`.
- `method='manual'`: returneaza/deschide URL-ul de autorizare si accepta URL-ul de callback
  sau codul de autorizare furnizat manual.
"""

from __future__ import annotations

import base64
import hashlib
import html
import importlib.util
import os
import secrets
import shutil
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

from .config import (
    DEFAULT_REDIRECT_URI,
    TokenData,
    browser_profile_dir,
    clear_tokens,
    load_client_settings,
    load_tokens,
    save_client_settings,
    save_tokens,
)

DEFAULT_SCOPES = (
    "user-read-private",
    "user-read-email",
    "user-library-read",
    "user-library-modify",
    "user-top-read",
    "user-read-recently-played",
    "user-read-currently-playing",
    "user-follow-read",
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-public",
    "playlist-modify-private",
)


class AuthError(RuntimeError):
    """Autentificarea sau deconectarea Spotify a esuat; mesajul nu contine secrete."""


def generate_pkce_pair() -> tuple[str, str]:
    """Genereaza `(code_verifier, code_challenge)` pentru OAuth 2.0 PKCE (S256)."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def validate_redirect_uri(redirect_uri: str) -> urllib.parse.ParseResult:
    """Valideaza redirect URI-ul si avertizeaza asupra regulii Spotify fara `localhost`."""
    parsed = urllib.parse.urlparse(redirect_uri.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AuthError(
            f"Redirect URI invalid: '{redirect_uri}'. Foloseste de exemplu {DEFAULT_REDIRECT_URI}."
        )
    if parsed.hostname.lower() == "localhost":
        raise AuthError(
            "Spotify nu permite 'localhost' in redirect URI (politica 2025/2026). "
            f"Foloseste IP loopback: {DEFAULT_REDIRECT_URI}"
        )
    return parsed


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
    accounts_base_url: str = "https://accounts.spotify.com",
    show_dialog: bool = False,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "scope": " ".join(scopes),
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
    }
    if show_dialog:
        params["show_dialog"] = "true"
    base = accounts_base_url.rstrip("/")
    return f"{base}/authorize?{urllib.parse.urlencode(params)}"


def parse_callback_input(raw_input: str, expected_state: str | None = None) -> str:
    """Extrage `code` dintr-un URL complet de callback sau direct dintr-un cod lipit."""
    text = raw_input.strip()
    if not text:
        raise AuthError("Nu am primit niciun URL de callback sau cod de autorizare.")
    if "://" in text or text.startswith("?") or "code=" in text or "error=" in text:
        if text.startswith("?"):
            query = urllib.parse.parse_qs(text[1:])
        elif "://" in text:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
        else:
            query = urllib.parse.parse_qs(text)
        if "error" in query:
            err = query["error"][0]
            raise AuthError(f"Autorizarea Spotify a fost refuzata: {err}")
        if expected_state is not None:
            got_state = (query.get("state") or [""])[0]
            if got_state != expected_state:
                raise AuthError("Parametrul OAuth 'state' nu se potriveste (posibil callback vechi sau invalid).")
        codes = query.get("code") or []
        if not codes or not codes[0].strip():
            raise AuthError("URL-ul de callback nu contine parametrul 'code'.")
        return codes[0].strip()
    return text


def exchange_code(
    *,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    accounts_base_url: str = "https://accounts.spotify.com",
    timeout_s: float = 20.0,
) -> TokenData:
    """Schimba codul OAuth PKCE pe `access_token` si `refresh_token`."""
    url = f"{accounts_base_url.rstrip('/')}/api/token"
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    try:
        resp = httpx.post(url, data=payload, timeout=timeout_s)
    except httpx.HTTPError as exc:
        raise AuthError(f"Eroare de retea la schimbul codului Spotify: {exc}") from exc
    if resp.status_code >= 400:
        detail = _safe_oauth_error(resp)
        raise AuthError(f"Schimbul de token Spotify a esuat ({resp.status_code}): {detail}")
    data = resp.json()
    expires_in = float(data.get("expires_in") or 3600)
    return TokenData(
        access_token=str(data["access_token"]),
        refresh_token=(str(data["refresh_token"]) if data.get("refresh_token") else None),
        expires_at=time.time() + expires_in,
        scope=str(data.get("scope") or ""),
        token_type=str(data.get("token_type") or "Bearer"),
        source="oauth",
    )


def refresh_access_token(
    *,
    client_id: str,
    refresh_token: str,
    accounts_base_url: str = "https://accounts.spotify.com",
    timeout_s: float = 20.0,
) -> TokenData:
    """Reimprospateaza `access_token` folosind `refresh_token`."""
    url = f"{accounts_base_url.rstrip('/')}/api/token"
    payload = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
    }
    try:
        resp = httpx.post(url, data=payload, timeout=timeout_s)
    except httpx.HTTPError as exc:
        raise AuthError(f"Eroare de retea la reimprospatarea tokenului Spotify: {exc}") from exc
    if resp.status_code >= 400:
        detail = _safe_oauth_error(resp)
        raise AuthError(
            f"Tokenul Spotify nu a putut fi reimprospatat ({resp.status_code}): {detail}. "
            "Reconecteaza-te cu `spotpilot login`."
        )
    data = resp.json()
    expires_in = float(data.get("expires_in") or 3600)
    return TokenData(
        access_token=str(data["access_token"]),
        refresh_token=str(data.get("refresh_token") or refresh_token),
        expires_at=time.time() + expires_in,
        scope=str(data.get("scope") or ""),
        token_type=str(data.get("token_type") or "Bearer"),
        source="refresh",
    )


def _safe_oauth_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error_description") or body.get("error") or resp.text
        return str(err)[:240]
    except Exception:
        return resp.text[:240]


def _fetch_profile(access_token: str, api_base_url: str, timeout_s: float = 15.0) -> dict[str, Any]:
    try:
        resp = httpx.get(
            f"{api_base_url.rstrip('/')}/me",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=timeout_s,
        )
    except httpx.HTTPError as exc:
        raise AuthError(f"Nu am putut verifica profilul Spotify (/me): {exc}") from exc
    if resp.status_code >= 400:
        raise AuthError(f"Verificarea profilului Spotify a esuat ({resp.status_code}).")
    return resp.json()


def _render_callback_html(ok: bool, message: str) -> bytes:
    title = "Spotpilot — Conectat la Spotify" if ok else "Spotpilot — Eroare conectare"
    color = "#1DB954" if ok else "#E11D48"
    heading = "Conectare reușită la Spotify" if ok else "Conectarea a eșuat"
    safe_msg = html.escape(message)
    body = f"""<!doctype html>
<html lang="ro">
<head>
  <meta charset="utf-8" />
  <title>{title}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: #121212; color: #f5f5f5; display: flex; align-items: center;
      justify-content: center; min-height: 100vh; margin: 0;
    }}
    .card {{
      background: #1e1e1e; border: 1px solid #2e2e2e; border-radius: 16px;
      padding: 32px; max-width: 460px; text-align: center;
      box-shadow: 0 20px 50px rgba(0,0,0,0.45);
    }}
    .badge {{
      display: inline-block; padding: 6px 14px; border-radius: 999px;
      background: {color}; color: #000; font-weight: 700; font-size: 13px; margin-bottom: 16px;
    }}
    h1 {{ font-size: 22px; margin: 0 0 12px; }}
    p {{ color: #b3b3b3; line-height: 1.5; margin: 0; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">Spotpilot</div>
    <h1>{heading}</h1>
    <p>{safe_msg}</p>
  </div>
</body>
</html>"""
    return body.encode("utf-8")


class _CallbackServer:
    """Server HTTP local pe `127.0.0.1` care prinde un singur callback OAuth."""

    def __init__(self, host: str, port: int, expected_path: str, expected_state: str) -> None:
        self.expected_path = expected_path or "/callback"
        self.expected_state = expected_state
        self.event = threading.Event()
        self.code: str | None = None
        self.error: str | None = None
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != parent.expected_path:
                    self.send_response(404)
                    self.end_headers()
                    return
                query = urllib.parse.parse_qs(parsed.query)
                if "error" in query:
                    parent.error = f"Autorizarea Spotify a fost refuzata: {query['error'][0]}"
                    payload = _render_callback_html(
                        False,
                        "Ai anulat sau respins autorizarea în Spotify. Poți închide această fereastră.",
                    )
                    self.send_response(400)
                else:
                    got_state = (query.get("state") or [""])[0]
                    code = (query.get("code") or [""])[0].strip()
                    if got_state != parent.expected_state:
                        parent.error = "Parametrul OAuth 'state' nu se potriveste."
                        payload = _render_callback_html(False, "State OAuth invalid.")
                        self.send_response(400)
                    elif not code:
                        parent.error = "Callback-ul nu contine parametrul 'code'."
                        payload = _render_callback_html(False, "Codul de autorizare lipseste.")
                        self.send_response(400)
                    else:
                        parent.code = code
                        payload = _render_callback_html(
                            True,
                            "Te-ai conectat cu succes! Poți închide acest tab și reveni la terminal sau agent.",
                        )
                        self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                parent.event.set()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        try:
            self.httpd = ThreadingHTTPServer((host, port), Handler)
        except OSError as exc:
            raise AuthError(
                f"Nu am putut porni serverul local de callback pe {host}:{port}: {exc}"
            ) from exc
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def wait(self, timeout_s: int) -> str:
        finished = self.event.wait(timeout=timeout_s)
        if not finished:
            raise AuthError(
                f"Conectarea prin browser a expirat dupa {timeout_s}s. Incearca din nou cu `spotpilot login`."
            )
        if self.error:
            raise AuthError(self.error)
        if not self.code:
            raise AuthError("Nu am primit codul de autorizare din browser.")
        return self.code

    def close(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


def playwright_available() -> bool:
    return importlib.util.find_spec("playwright") is not None


def _open_playwright_browser(auth_url: str, callback_server: _CallbackServer, timeout_s: int) -> str:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise AuthError(
            "Playwright nu este instalat. Foloseste metoda implicita (`method='auto'`) "
            "sau instaleaza `spotpilot[browser]`."
        ) from exc

    profile = browser_profile_dir()
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        channel = "msedge" if os.name == "nt" else None
        launch_kwargs: dict[str, Any] = {"headless": False}
        if channel:
            launch_kwargs["channel"] = channel
        try:
            context = p.chromium.launch_persistent_context(str(profile), **launch_kwargs)
        except Exception:
            context = p.chromium.launch_persistent_context(str(profile), headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(auth_url, wait_until="domcontentloaded")
            return callback_server.wait(timeout_s)
        finally:
            context.close()


def authenticate(
    *,
    method: str = "auto",
    client_id: str | None = None,
    redirect_uri: str | None = None,
    timeout_s: int = 300,
    show_dialog: bool = False,
    callback_input: str | None = None,
) -> dict[str, Any]:
    """Conecteaza contul Spotify prin OAuth 2.0 PKCE si salveaza tokenurile in siguranta."""
    settings = load_client_settings()
    cid = (client_id or settings.client_id or "").strip()
    if not cid:
        raise AuthError(
            "Lipseste `SPOTPILOT_CLIENT_ID` (Spotify Developer App Client ID). "
            "Creeaza o aplicatie in https://developer.spotify.com/dashboard cu Redirect URI "
            f"`{DEFAULT_REDIRECT_URI}`, apoi ruleaza `spotpilot login --client-id <CLIENT_ID>` "
            "sau seteaza variabila de mediu `SPOTPILOT_CLIENT_ID`."
        )

    r_uri = (redirect_uri or settings.redirect_uri or DEFAULT_REDIRECT_URI).strip()
    parsed = validate_redirect_uri(r_uri)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host = parsed.hostname or "127.0.0.1"

    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(24)
    auth_url = build_authorize_url(
        client_id=cid,
        redirect_uri=r_uri,
        state=state,
        code_challenge=challenge,
        accounts_base_url=settings.accounts_base_url,
        show_dialog=show_dialog,
    )

    chosen = method.strip().lower()
    if chosen not in ("auto", "browser", "playwright", "manual"):
        raise AuthError(f"Metoda de autentificare necunoscuta: '{method}'. Foloseste auto, playwright sau manual.")

    if chosen == "manual":
        if callback_input:
            code = parse_callback_input(callback_input, expected_state=state)
        else:
            webbrowser.open(auth_url)
            raise AuthError(
                f"Deschide acest URL in browser si apoi apeleaza din nou cu callback_input:\n{auth_url}"
            )
    else:
        server = _CallbackServer(host, port, parsed.path or "/callback", state)
        server.start()
        try:
            if chosen == "playwright":
                code = _open_playwright_browser(auth_url, server, timeout_s)
            else:
                opened = webbrowser.open(auth_url)
                if not opened:
                    # Chiar daca webbrowser.open intoarce False pe unele sisteme, callback-ul poate veni
                    # daca utilizatorul deschide URL-ul manual; asteptam timeout-ul configurat.
                    pass
                code = server.wait(timeout_s)
        finally:
            server.close()

    tokens = exchange_code(
        client_id=cid,
        code=code,
        redirect_uri=r_uri,
        code_verifier=verifier,
        accounts_base_url=settings.accounts_base_url,
    )
    profile = _fetch_profile(tokens.access_token, settings.api_base_url)

    save_client_settings(client_id=cid, redirect_uri=r_uri)
    stored_in = save_tokens(tokens)

    return {
        "logged_in": True,
        "user": profile.get("display_name") or profile.get("id"),
        "user_id": profile.get("id"),
        "country": profile.get("country"),
        "product": profile.get("product"),
        "scopes": tokens.scope.split() if tokens.scope else list(DEFAULT_SCOPES),
        "storage": stored_in,
        "redirect_uri": r_uri,
    }


def disconnect(*, forget_browser: bool = False) -> dict[str, Any]:
    """Deconecteaza contul Spotify: sterge tokenurile locale si optional profilul de browser."""
    cleared = clear_tokens()
    browser_removed = False
    profile = browser_profile_dir()
    if forget_browser and profile.exists():
        shutil.rmtree(profile, ignore_errors=True)
        browser_removed = True
    return {
        "disconnected": True,
        "cleared": cleared,
        "browser_profile_removed": browser_removed,
    }


def ensure_valid_tokens() -> TokenData:
    """Returneaza tokenuri valide, reimprospatandu-le automat daca au expirat."""
    tokens = load_tokens()
    if tokens is None:
        raise AuthError(
            "Nu esti conectat la Spotify. Conecteaza-te prin browser cu `spotpilot login` "
            "(sau instrumentul MCP `spotify_login`)."
        )
    if tokens.is_expired() and tokens.refresh_token:
        settings = load_client_settings()
        if not settings.client_id:
            raise AuthError(
                "Tokenul Spotify a expirat si lipseste `SPOTPILOT_CLIENT_ID` pentru refresh. "
                "Reconecteaza-te cu `spotpilot login`."
            )
        refreshed = refresh_access_token(
            client_id=settings.client_id,
            refresh_token=tokens.refresh_token,
            accounts_base_url=settings.accounts_base_url,
        )
        if tokens.source in ("keyring", "file"):
            save_tokens(refreshed)
        refreshed.source = tokens.source
        return refreshed
    return tokens


def status() -> dict[str, Any]:
    """Verifica daca exista un cont Spotify conectat si functional, fara a expune tokenuri."""
    settings = load_client_settings()
    tokens = load_tokens()
    if tokens is None:
        return {
            "logged_in": False,
            "client_id_configured": bool(settings.client_id),
            "redirect_uri": settings.redirect_uri,
            "reason": "Nu exista tokenuri salvate. Ruleaza `spotpilot login` sau `/spotpilot-connect`.",
        }
    try:
        valid = ensure_valid_tokens()
        profile = _fetch_profile(valid.access_token, settings.api_base_url)
        return {
            "logged_in": True,
            "user": profile.get("display_name") or profile.get("id"),
            "user_id": profile.get("id"),
            "country": profile.get("country"),
            "product": profile.get("product"),
            "token_source": valid.source,
            "scopes": valid.scope.split() if valid.scope else [],
            "client_id_configured": bool(settings.client_id),
            "redirect_uri": settings.redirect_uri,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "logged_in": False,
            "token_source": tokens.source,
            "client_id_configured": bool(settings.client_id),
            "redirect_uri": settings.redirect_uri,
            "error": str(exc),
        }
