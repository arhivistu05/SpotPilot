"""Contractul comun pentru adaptoarele de instalare (Antigravity, Claude Code, Codex, opencode)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

PLUGIN = "spotpilot"
MARKETPLACE = "spotpilot-marketplace"
DEFAULT_SOURCE = "FiredMosquito831/Spotpilot"


def server_command(python_exe: str) -> list[str]:
    mcp_bin = shutil.which("spotpilot-mcp")
    if mcp_bin:
        return [mcp_bin]
    return [python_exe, "-m", "spotpilot.mcp_server"]


@dataclass(frozen=True)
class Capabilities:
    scopes: tuple[str, ...]
    needs_restart: bool
    notes: str = ""


@dataclass(frozen=True)
class Step:
    target: str
    action: str
    status: str  # ok | skipped | warning | error
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "target": self.target,
            "action": self.action,
            "status": self.status,
            "detail": self.detail,
        }


def normalize_scope(scope: str) -> str:
    sc = scope.strip().lower()
    if sc in ("project", "local"):
        return "local"
    if sc == "global":
        return "global"
    if sc == "all":
        return "all"
    raise ValueError(f"Scope invalid: '{scope}'. Foloseste global, project/local sau all.")


def _default_run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return proc.returncode, out
    except FileNotFoundError:
        return 127, f"comanda '{cmd[0]}' nu a fost gasita"
    except subprocess.TimeoutExpired:
        return 124, f"comanda '{cmd[0]}' a expirat"


@dataclass
class Ctx:
    home: Path
    project_dir: Path
    python: str
    source: str = DEFAULT_SOURCE
    plugin: str = PLUGIN
    marketplace: str = MARKETPLACE
    include_mcp: bool = True
    include_skills: bool = True
    run: Callable[[list[str], Path | None], tuple[int, str]] = _default_run
    which: Callable[[str], str | None] = shutil.which
    _state_cache: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def state_file(self) -> Path:
        override = os.environ.get("SPOTPILOT_HOME", "").strip()
        root = Path(override).expanduser() if override else (self.home / ".spotpilot")
        return root / "installs.json"

    def load_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_state(self, data: dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def step_from_result(target: str, action: str, code: int, out: str) -> Step:
    snippet = (out or "").strip()[:300]
    if code == 0:
        return Step(target, action, "ok", snippet or "ok")
    if "already" in snippet.lower():
        return Step(target, action, "ok", snippet)
    return Step(target, action, "error", snippet or f"exit code {code}")


def cleanup_step(target: str, action: str, code: int, out: str) -> Step:
    snippet = (out or "").strip()[:300]
    if code == 0:
        return Step(target, action, "ok", snippet or "curatat")
    return Step(target, action, "skipped", snippet or "nu era instalat")


class Harness:
    name: str = ""
    cli: str = ""
    capabilities = Capabilities(scopes=("global",), needs_restart=False)

    def check_scope(self, scope: str) -> str:
        norm = normalize_scope(scope)
        allowed = {normalize_scope(s) for s in self.capabilities.scopes}
        if norm not in allowed:
            raise ValueError(
                f"{self.name} nu suporta scope '{scope}' (suportate: {', '.join(self.capabilities.scopes)})."
            )
        return norm

    def expand(self, scope: str) -> list[str]:
        norm = normalize_scope(scope)
        if norm == "all":
            return [normalize_scope(s) for s in self.capabilities.scopes]
        return [self.check_scope(norm)]

    def cli_present(self, ctx: Ctx) -> bool:
        return not self.cli or ctx.which(self.cli) is not None

    def record(self, ctx: Ctx, scope: str, item: dict[str, Any]) -> None:
        state = ctx.load_state()
        items = state.setdefault(self.name, {}).setdefault(scope, [])
        if item not in items:
            items.append(item)
        ctx.save_state(state)

    def recorded(self, ctx: Ctx, scope: str) -> list[dict[str, Any]]:
        return list(ctx.load_state().get(self.name, {}).get(scope, []))

    def forget(self, ctx: Ctx, scope: str) -> None:
        state = ctx.load_state()
        if self.name in state and scope in state[self.name]:
            state[self.name].pop(scope, None)
            ctx.save_state(state)

    def install(self, ctx: Ctx, scope: str) -> list[Step]:
        raise NotImplementedError

    def uninstall(self, ctx: Ctx, scope: str = "all") -> list[Step]:
        raise NotImplementedError

    def update(self, ctx: Ctx, scope: str) -> list[Step]:
        return self.install(ctx, scope)

    def doctor(self, ctx: Ctx) -> list[Step]:
        raise NotImplementedError
