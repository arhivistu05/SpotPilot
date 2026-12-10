"""Instalare, dezinstalare, actualizare si diagnostic (doctor) pentru Spotpilot."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from . import auth
from .config import find_dotenv, load_client_settings
from .harnesses import DEFAULT_SOURCE, REGISTRY, TARGETS, Ctx, Step


def _make_ctx(
    *,
    source: str = DEFAULT_SOURCE,
    include_mcp: bool = True,
    include_skills: bool = True,
    home: Path | None = None,
    project_dir: Path | None = None,
) -> Ctx:
    return Ctx(
        home=home or Path.home(),
        project_dir=project_dir or Path.cwd(),
        python=sys.executable,
        source=source,
        include_mcp=include_mcp,
        include_skills=include_skills,
    )


def _select_targets(targets: list[str] | None) -> list[str]:
    if not targets:
        return list(TARGETS)
    unknown = [t for t in targets if t not in REGISTRY]
    if unknown:
        raise ValueError(f"Tinte necunoscute: {', '.join(unknown)}. Disponibile: {', '.join(TARGETS)}")
    return list(targets)


def install(
    *,
    targets: list[str] | None = None,
    scope: str = "global",
    source: str = DEFAULT_SOURCE,
    include_mcp: bool = True,
    include_skills: bool = True,
    ctx: Ctx | None = None,
) -> list[Step]:
    env = ctx or _make_ctx(source=source, include_mcp=include_mcp, include_skills=include_skills)
    steps: list[Step] = []
    for name in _select_targets(targets):
        harness = REGISTRY[name]
        if scope != "all" and scope not in harness.capabilities.scopes and not (
            scope == "local" and "project" in harness.capabilities.scopes
        ):
            steps.append(Step(name, "install", "skipped", f"nu suporta scope '{scope}'"))
            continue
        steps.extend(harness.install(env, scope))
    return steps


def uninstall(
    *,
    targets: list[str] | None = None,
    scope: str = "all",
    ctx: Ctx | None = None,
) -> list[Step]:
    env = ctx or _make_ctx()
    steps: list[Step] = []
    for name in _select_targets(targets):
        steps.extend(REGISTRY[name].uninstall(env, scope))
    return steps


def update(
    *,
    targets: list[str] | None = None,
    scope: str = "global",
    source: str = DEFAULT_SOURCE,
    ctx: Ctx | None = None,
) -> list[Step]:
    return install(targets=targets, scope=scope, source=source, ctx=ctx)


def doctor(*, ctx: Ctx | None = None) -> list[Step]:
    env = ctx or _make_ctx()
    steps: list[Step] = []

    mcp_bin = shutil.which("spotpilot-mcp")
    steps.append(
        Step(
            "package",
            "spotpilot-mcp in PATH",
            "ok" if mcp_bin else "warning",
            mcp_bin or f"foloseste fallback {sys.executable} -m spotpilot.mcp_server",
        )
    )

    settings = load_client_settings()
    steps.append(
        Step(
            "config",
            "SPOTPILOT_CLIENT_ID",
            "ok" if settings.client_id else "warning",
            f"configurat ({settings.source})" if settings.client_id else "lipseste; ruleaza spotpilot login --client-id <ID>",
        )
    )
    dotenv = find_dotenv()
    steps.append(Step("config", ".env", "ok", str(dotenv) if dotenv else "absent (optional)"))

    auth_info = auth.status()
    if auth_info.get("logged_in"):
        steps.append(
            Step(
                "auth",
                "Spotify session",
                "ok",
                f"conectat ca {auth_info.get('user')} ({auth_info.get('token_source')})",
            )
        )
    else:
        steps.append(
            Step(
                "auth",
                "Spotify session",
                "warning",
                auth_info.get("reason") or auth_info.get("error") or "neconectat",
            )
        )

    for name in TARGETS:
        steps.extend(REGISTRY[name].doctor(env))
    return steps
