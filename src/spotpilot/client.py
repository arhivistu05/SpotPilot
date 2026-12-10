"""Client HTTP pentru Spotify Web API cu auto-refresh de token si retry pe rate limit."""

from __future__ import annotations

import time
from typing import Any

import httpx

from .auth import AuthError, ensure_valid_tokens, refresh_access_token
from .config import TokenData, load_client_settings, save_tokens


class SpotifyAPIError(RuntimeError):
    """Eroare returnata de Spotify Web API."""

    def __init__(self, status_code: int, message: str, path: str = "") -> None:
        self.status_code = status_code
        self.message = message
        self.path = path
        super().__init__(f"Spotify API {status_code} ({path}): {message}" if path else f"Spotify API {status_code}: {message}")


class SpotifyClient:
    """Wrapper `httpx.Client` pentru apeluri autentificate catre Spotify Web API."""

    def __init__(
        self,
        tokens: TokenData | None = None,
        *,
        api_base_url: str | None = None,
        accounts_base_url: str | None = None,
        client_id: str | None = None,
        market: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        settings = load_client_settings()
        self.api_base_url = (api_base_url or settings.api_base_url).rstrip("/")
        self.accounts_base_url = (accounts_base_url or settings.accounts_base_url).rstrip("/")
        self.client_id = client_id if client_id is not None else settings.client_id
        self.market = market if market is not None else settings.market
        self._tokens = tokens
        self._http = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> SpotifyClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _get_tokens(self) -> TokenData:
        if self._tokens is None:
            self._tokens = ensure_valid_tokens()
        elif self._tokens.is_expired() and self._tokens.refresh_token and self.client_id:
            self._refresh()
        return self._tokens

    def _refresh(self) -> None:
        if not self._tokens or not self._tokens.refresh_token:
            raise AuthError("Sesiunea Spotify a expirat si nu exista refresh_token. Reconecteaza-te cu `spotpilot login`.")
        if not self.client_id:
            raise AuthError("Lipseste SPOTPILOT_CLIENT_ID pentru reimprospatarea tokenului.")
        refreshed = refresh_access_token(
            client_id=self.client_id,
            refresh_token=self._tokens.refresh_token,
            accounts_base_url=self.accounts_base_url,
        )
        if self._tokens.source in ("keyring", "file"):
            save_tokens(refreshed)
        refreshed.source = self._tokens.source
        self._tokens = refreshed

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_refresh: bool = True,
    ) -> Any:
        url = path if path.startswith("http") else f"{self.api_base_url}/{path.lstrip('/')}"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}

        for attempt in range(3):
            tokens = self._get_tokens()
            headers = {
                "Authorization": f"Bearer {tokens.access_token}",
                "Accept": "application/json",
            }
            try:
                resp = self._http.request(
                    method.upper(),
                    url,
                    params=clean_params or None,
                    json=json_body,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise SpotifyAPIError(0, f"Eroare de retea: {exc}", path) from exc

            if resp.status_code == 401 and allow_refresh and tokens.refresh_token and self.client_id:
                self._refresh()
                allow_refresh = False
                continue

            if resp.status_code == 429 and attempt < 2:
                retry_after = float(resp.headers.get("Retry-After") or "1")
                time.sleep(min(max(retry_after, 0.2), 5.0))
                continue

            if resp.status_code >= 400:
                raise SpotifyAPIError(resp.status_code, _extract_error_message(resp), path)

            if resp.status_code == 204 or not resp.content:
                return {}
            try:
                return resp.json()
            except ValueError:
                return {"raw": resp.text}

        raise SpotifyAPIError(429, "Prea multe cereri catre Spotify (rate limit).", path)

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, json_body: dict[str, Any] | None = None, **params: Any) -> Any:
        return self.request("POST", path, params=params, json_body=json_body)

    def put(self, path: str, json_body: dict[str, Any] | None = None, **params: Any) -> Any:
        return self.request("PUT", path, params=params, json_body=json_body)

    def delete(self, path: str, json_body: dict[str, Any] | None = None, **params: Any) -> Any:
        return self.request("DELETE", path, params=params, json_body=json_body)


def _extract_error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        err = data.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or err)
        else:
            msg = str(err or data.get("error_description") or resp.text)
    except Exception:
        msg = resp.text
    msg = msg.strip()[:300]
    if resp.status_code == 403 and "scope" not in msg.lower():
        msg += " (Verifica permisiunile / modul Development pe Spotify Developer Dashboard si abonamentul Premium.)"
    return msg
