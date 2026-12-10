"""Adaptor OpenAI Codex si opencode."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..skills import copy_commands_to, install_skill_tree
from .base import (
    PLUGIN,
    Capabilities,
    Ctx,
    Harness,
    Step,
    cleanup_step,
    normalize_scope,
    server_command,
    step_from_result,
)


class CodexHarness(Harness):
    name = "codex"
    cli = "codex"
    capabilities = Capabilities(
        scopes=("global", "project"),
        needs_restart=True,
        notes="Instaleaza serverul MCP cu `codex mcp add` si skill-ul in ~/.agents/skills/spotpilot.",
    )

    def _skill_dir(self, ctx: Ctx, scope: str) -> Path:
        root = ctx.home if normalize_scope(scope) == "global" else ctx.project_dir
        return root / ".agents" / "skills" / PLUGIN

    def install(self, ctx: Ctx, scope: str) -> list[Step]:
        norm = self.check_scope(scope)
        steps: list[Step] = []
        if ctx.include_mcp:
            if self.cli_present(ctx):
                code, out = ctx.run(["codex", "mcp", "add", PLUGIN, "--", *server_command(ctx.python)], None)
                steps.append(step_from_result(self.name, "mcp add", code, out))
                if code == 0 or "already" in out.lower():
                    self.record(ctx, norm, {"kind": "codex-mcp", "name": PLUGIN})
            else:
                steps.append(Step(self.name, "mcp add", "skipped", "CLI-ul 'codex' nu este in PATH"))
        if ctx.include_skills:
            dest = install_skill_tree(self._skill_dir(ctx, norm))
            copy_commands_to(dest / "commands")
            self.record(ctx, norm, {"kind": "skill-dir", "path": str(dest)})
            steps.append(Step(self.name, f"skill ({norm})", "ok", str(dest)))
        return steps

    def uninstall(self, ctx: Ctx, scope: str = "all") -> list[Step]:
        steps: list[Step] = []
        if self.cli_present(ctx):
            code, out = ctx.run(["codex", "mcp", "remove", PLUGIN], None)
            steps.append(cleanup_step(self.name, "mcp remove", code, out))
        for sc in self.expand(scope):
            dest = self._skill_dir(ctx, sc)
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
                steps.append(Step(self.name, f"skill remove ({sc})", "ok", str(dest)))
            self.forget(ctx, sc)
        return steps or [Step(self.name, "uninstall", "skipped", "nu era instalat")]

    def doctor(self, ctx: Ctx) -> list[Step]:
        if self.cli_present(ctx):
            code, out = ctx.run(["codex", "mcp", "list"], None)
            if code == 0 and PLUGIN in out:
                return [Step(self.name, "global", "ok", "MCP prezent in 'codex mcp list'")]
        if self._skill_dir(ctx, "global").is_dir():
            return [Step(self.name, "global", "ok", "skill instalat in ~/.agents/skills/spotpilot")]
        return [Step(self.name, "status", "skipped", "nu e instalat in Codex")]


class OpencodeHarness(Harness):
    name = "opencode"
    cli = ""
    capabilities = Capabilities(
        scopes=("global", "project"),
        needs_restart=True,
        notes="Scrie configuratia MCP si skill-ul in opencode.json.",
    )

    def _cfg_path(self, ctx: Ctx, scope: str) -> Path:
        if normalize_scope(scope) == "global":
            return ctx.home / ".config" / "opencode" / "opencode.json"
        return ctx.project_dir / "opencode.json"

    def _skill_dir(self, ctx: Ctx, scope: str) -> Path:
        if normalize_scope(scope) == "global":
            return ctx.home / ".config" / "opencode" / "skills" / PLUGIN
        return ctx.project_dir / ".opencode" / "skills" / PLUGIN

    def _read_json(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}

    def install(self, ctx: Ctx, scope: str) -> list[Step]:
        norm = self.check_scope(scope)
        cfg = self._cfg_path(ctx, norm)
        try:
            data = self._read_json(cfg)
        except json.JSONDecodeError as exc:
            return [Step(self.name, "config", "error", f"{cfg} nu este JSON valid: {exc}")]

        steps: list[Step] = []
        if ctx.include_mcp:
            data.setdefault("mcp", {})[PLUGIN] = {
                "type": "local",
                "command": server_command(ctx.python),
                "enabled": True,
            }
            self.record(ctx, norm, {"kind": "json-key", "path": str(cfg), "key": f"mcp.{PLUGIN}"})
            steps.append(Step(self.name, f"{norm} mcp", "ok", f"{cfg}: mcp.{PLUGIN}"))
        if ctx.include_skills:
            dest = install_skill_tree(self._skill_dir(ctx, norm))
            copy_commands_to(dest / "commands")
            self.record(ctx, norm, {"kind": "skill-dir", "path": str(dest)})
            steps.append(Step(self.name, f"{norm} skill", "ok", str(dest)))

        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return steps

    def uninstall(self, ctx: Ctx, scope: str = "all") -> list[Step]:
        steps: list[Step] = []
        for sc in self.expand(scope):
            cfg = self._cfg_path(ctx, sc)
            if cfg.is_file():
                try:
                    data = self._read_json(cfg)
                    if isinstance(data.get("mcp"), dict) and PLUGIN in data["mcp"]:
                        data["mcp"].pop(PLUGIN, None)
                        cfg.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                        steps.append(Step(self.name, f"{sc} mcp", "ok", f"eliminat din {cfg}"))
                except json.JSONDecodeError:
                    pass
            dest = self._skill_dir(ctx, sc)
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
                steps.append(Step(self.name, f"{sc} skill", "ok", f"sters {dest}"))
            self.forget(ctx, sc)
        return steps or [Step(self.name, "uninstall", "skipped", "nu era instalat")]

    def doctor(self, ctx: Ctx) -> list[Step]:
        for sc in ("global", "local"):
            cfg = self._cfg_path(ctx, sc)
            if cfg.is_file():
                try:
                    data = self._read_json(cfg)
                    if PLUGIN in (data.get("mcp") or {}):
                        return [Step(self.name, sc, "ok", f"MCP configurat in {cfg}")]
                except json.JSONDecodeError:
                    return [Step(self.name, sc, "error", f"{cfg} JSON invalid")]
        return [Step(self.name, "status", "skipped", "nu e instalat in opencode")]
