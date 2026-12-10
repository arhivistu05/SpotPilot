"""Configurare si stocare securizata pentru Spotpilot (keyring, .env, config.json).

Tokenurile OAuth (access_token + refresh_token) sunt salvate in Credential Manager /
Keyring sub serviciul `spotpilot`, cu fallback la `~/.spotpilot/config.json` (chmod 600)
cand keyring nu este disponibil. Tokenurile nu sunt afisate niciodata.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

KEYRING_SERVICE = "spotpilot"
KEYRING_ACCOUNT = "oauth_tokens"

DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
DEFAULT_API_BASE_URL = "https://api.spotify.com/v1"
DEFAULT_ACCOUNTS_BASE_URL = "https://accounts.spotify.com"


class SettingsError(RuntimeError):
    """Configuratie lipsa sau invalida pentru Spotpilot."""


@dataclass
class TokenData:
    access_token: str
    refresh_token: str | None = None
    expires_at: float = 0.0
    scope: str = ""
    token_type: str = "Bearer"
    source: str = "unknown"

    def is_expired(self, leeway_s: int = 60) -> bool:
        if not self.expires_at:
            return False
        return time.time() >= (self.expires_at - leeway_s)

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "scope": self.scope,
            "token_type": self.token_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], source: str = "unknown") -> TokenData | None:
        access = str(data.get("access_token") or "").strip()
        if not access:
            return None
        return cls(
            access_token=access,
            refresh_token=(str(data["refresh_token"]).strip() if data.get("refresh_token") else None),
            expires_at=float(data.get("expires_at") or 0.0),
            scope=str(data.get("scope") or "").strip(),
            token_type=str(data.get("token_type") or "Bearer").strip(),
            source=source,
        )


@dataclass
class ClientSettings:
    client_id: str | None
    redirect_uri: str = DEFAULT_REDIRECT_URI
    market: str | None = None
    api_base_url: str = DEFAULT_API_BASE_URL
    accounts_base_url: str = DEFAULT_ACCOUNTS_BASE_URL
    source: str = "default"


def config_dir() -> Path:
    override = os.environ.get("SPOTPILOT_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".spotpilot"


def config_file() -> Path:
    return config_dir() / "config.json"


def browser_profile_dir() -> Path:
    return config_dir() / "browser-profile"


def find_dotenv(start: Path | None = None) -> Path | None:
    cur = (start or Path.cwd()).resolve()
    for parent in (cur, *cur.parents):
        candidate = parent / ".env"
        if candidate.is_file():
            return candidate
    return None


def parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _env_or_dotenv(name: str, dotenv_values: dict[str, str]) -> tuple[str | None, str | None]:
    env_val = os.environ.get(name, "").strip()
    if env_val:
        return env_val, "env"
    dot_val = dotenv_values.get(name, "").strip()
    if dot_val:
        return dot_val, "dotenv"
    return None, None


def _read_config_json() -> dict[str, Any]:
    path = config_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_config_json(data: dict[str, Any]) -> None:
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    if sys.platform != "win32":
        try:
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def _keyring_module():
    if os.environ.get("SPOTPILOT_DISABLE_KEYRING", "").strip() == "1":
        return None
    try:
        import keyring
        return keyring
    except Exception:
        return None


def _keyring_get() -> TokenData | None:
    kr = _keyring_module()
    if kr is None:
        return None
    try:
        raw = kr.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except Exception:
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return TokenData.from_dict(parsed, source="keyring")
    except json.JSONDecodeError:
        return None
    return None


def _keyring_set(tokens: TokenData) -> bool:
    kr = _keyring_module()
    if kr is None:
        return False
    try:
        kr.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, json.dumps(tokens.to_storage_dict()))
        return True
    except Exception:
        return False


def _keyring_delete() -> bool:
    kr = _keyring_module()
    if kr is None:
        return False
    try:
        kr.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
        return True
    except Exception:
        return False


def load_client_settings() -> ClientSettings:
    dotenv_path = find_dotenv()
    dotenv_vals = parse_dotenv(dotenv_path) if dotenv_path else {}
    cfg = _read_config_json()

    client_id, client_source = _env_or_dotenv("SPOTPILOT_CLIENT_ID", dotenv_vals)
    if not client_id:
        cfg_cid = str(cfg.get("client_id") or "").strip()
        if cfg_cid:
            client_id = cfg_cid
            client_source = "config"

    redirect_uri, _ = _env_or_dotenv("SPOTPILOT_REDIRECT_URI", dotenv_vals)
    if not redirect_uri:
        redirect_uri = str(cfg.get("redirect_uri") or DEFAULT_REDIRECT_URI).strip()

    market, _ = _env_or_dotenv("SPOTPILOT_MARKET", dotenv_vals)
    if not market:
        raw_m = str(cfg.get("market") or "").strip()
        market = raw_m or None

    api_base, _ = _env_or_dotenv("SPOTPILOT_API_BASE_URL", dotenv_vals)
    accounts_base, _ = _env_or_dotenv("SPOTPILOT_ACCOUNTS_BASE_URL", dotenv_vals)

    return ClientSettings(
        client_id=client_id,
        redirect_uri=redirect_uri or DEFAULT_REDIRECT_URI,
        market=market,
        api_base_url=(api_base or DEFAULT_API_BASE_URL).rstrip("/"),
        accounts_base_url=(accounts_base or DEFAULT_ACCOUNTS_BASE_URL).rstrip("/"),
        source=client_source or "default",
    )


def save_client_settings(
    client_id: str | None = None,
    redirect_uri: str | None = None,
    market: str | None = None,
) -> None:
    cfg = _read_config_json()
    if client_id is not None:
        cfg["client_id"] = client_id.strip()
    if redirect_uri is not None:
        cfg["redirect_uri"] = redirect_uri.strip()
    if market is not None:
        cfg["market"] = market.strip().upper()
    _write_config_json(cfg)


def load_tokens() -> TokenData | None:
    dotenv_path = find_dotenv()
    dotenv_vals = parse_dotenv(dotenv_path) if dotenv_path else {}

    env_access, env_source = _env_or_dotenv("SPOTPILOT_ACCESS_TOKEN", dotenv_vals)
    env_refresh, _ = _env_or_dotenv("SPOTPILOT_REFRESH_TOKEN", dotenv_vals)
    if env_access:
        return TokenData(
            access_token=env_access,
            refresh_token=env_refresh,
            expires_at=0.0,
            source=env_source or "env",
        )

    kr_tokens = _keyring_get()
    if kr_tokens is not None:
        return kr_tokens

    cfg = _read_config_json()
    raw_tokens = cfg.get("tokens")
    if isinstance(raw_tokens, dict):
        file_tokens = TokenData.from_dict(raw_tokens, source="file")
        if file_tokens is not None:
            # Migram automat din fisier in keyring daca keyring e disponibil.
            if _keyring_set(file_tokens):
                cfg.pop("tokens", None)
                _write_config_json(cfg)
                file_tokens.source = "keyring"
            return file_tokens
    return None


def save_tokens(tokens: TokenData) -> str:
    """Salveaza tokenurile in keyring (sau in config.json daca keyring nu e disponibil)."""
    cfg = _read_config_json()
    if _keyring_set(tokens):
        if "tokens" in cfg:
            cfg.pop("tokens", None)
            _write_config_json(cfg)
        return "keyring"

    cfg["tokens"] = tokens.to_storage_dict()
    _write_config_json(cfg)
    return "file"


def clear_tokens() -> list[str]:
    """Sterge tokenurile din toate locurile locale de stocare."""
    cleared: list[str] = []
    if _keyring_delete():
        cleared.append("keyring")
    cfg = _read_config_json()
    if "tokens" in cfg:
        cfg.pop("tokens", None)
        _write_config_json(cfg)
        cleared.append("config.json")
    return cleared


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    return "***"


def auto_confirm_enabled() -> bool:
    return os.environ.get("SPOTPILOT_AUTO_CONFIRM", "").strip() == "1"
