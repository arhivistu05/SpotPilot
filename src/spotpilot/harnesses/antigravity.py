"""Adaptor Google Antigravity (agy): global only (MCP + plugin cu skill-uri si comenzi)."""

from __future__ import annotations

import shutil
from pathlib import Path

from .base import (
    PLUGIN,
    Capabilities,
    Ctx,
    Harness,
    Step,
    cleanup_step,
    server_command,
    step_from_result,
)


def plugin_dir_for(ctx: Ctx) -> Path | None:
    src = Path(ctx.source)
    if src.is_dir():
        candidate = src / "plugins" / ctx.plugin
        if candidate.is_dir():
            return candidate
    clone = ctx.home / ".spotpilot" / "repo"
    if clone.exists():
        ctx.run(["git", "-C", str(clone), "pull", "--ff-only"], None)
    else:
        clone.parent.mkdir(parents=True, exist_ok=True)
        code, _ = ctx.run(["git", "clone", f"https://github.com/{ctx.source}.git", str(clone)], None)
        if code != 0:
            return None
    candidate = clone / "plugins" / ctx.plugin
    return candidate if candidate.is_dir() else None


class AntigravityHarness(Harness):
    name = "antigravity"
    cli = "agy"
    capabilities = Capabilities(
        scopes=("global",),
        needs_restart=False,
        notes="Antigravity instaleaza pluginul si MCP-ul global (~/.gemini/config/plugins/spotpilot).",
    )

    def _gemini_plugin_dir(self, ctx: Ctx) -> Path:
        return ctx.home / ".gemini" / "config" / "plugins" / ctx.plugin

    def install(self, ctx: Ctx, scope: str) -> list[Step]:
        self.check_scope(scope)
        steps: list[Step] = []
        plugin_dir = plugin_dir_for(ctx)

        if self.cli_present(ctx):
            if ctx.include_mcp:
                code, out = ctx.run(["agy", "mcp", "add", PLUGIN, "--", *server_command(ctx.python)], None)
                steps.append(step_from_result(self.name, "mcp add", code, out))
                if code == 0 or "already" in out.lower():
                    self.record(ctx, "global", {"kind": "agy-mcp", "name": PLUGIN})
            if ctx.include_skills and plugin_dir is not None:
                code, out = ctx.run(["agy", "plugin", "install", str(plugin_dir)], None)
                steps.append(step_from_result(self.name, "plugin install", code, out))
                if code == 0 or "already" in out.lower():
                    self.record(ctx, "global", {"kind": "agy-plugin", "name": ctx.plugin, "path": str(plugin_dir)})
            return steps

        # Fallback curat daca CLI-ul `agy` nu e in PATH: copiem pluginul in ~/.gemini/config/plugins/spotpilot
        if plugin_dir is None:
            return [Step(self.name, "install", "skipped", "CLI-ul 'agy' nu e in PATH si folderul pluginului lipseste")]
        dest = self._gemini_plugin_dir(ctx)
        if dest.resolve() != plugin_dir.resolve():
            shutil.copytree(plugin_dir, dest, dirs_exist_ok=True)
        self.record(ctx, "global", {"kind": "gemini-plugin-dir", "name": ctx.plugin, "path": str(dest)})
        steps.append(Step(self.name, "plugin copy", "ok", f"copiat in {dest} (reporneste/reincarca Antigravity)"))
        return steps

    def uninstall(self, ctx: Ctx, scope: str = "all") -> list[Step]:
        self.expand(scope)
        steps: list[Step] = []
        if self.cli_present(ctx):
            code, out = ctx.run(["agy", "mcp", "remove", PLUGIN], None)
            steps.append(cleanup_step(self.name, "mcp remove", code, out))
            code, out = ctx.run(["agy", "plugin", "uninstall", ctx.plugin], None)
            steps.append(cleanup_step(self.name, "plugin uninstall", code, out))
        dest = self._gemini_plugin_dir(ctx)
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
            steps.append(Step(self.name, "plugin dir", "ok", f"sters {dest}"))
        self.forget(ctx, "global")
        return steps or [Step(self.name, "uninstall", "skipped", "nu era instalat")]

    def doctor(self, ctx: Ctx) -> list[Step]:
        if self.cli_present(ctx):
            code, out = ctx.run(["agy", "mcp", "list"], None)
            if code == 0 and PLUGIN in out:
                return [Step(self.name, "global", "ok", "instalat (apare in 'agy mcp list')")]
        dest = self._gemini_plugin_dir(ctx)
        if dest.is_dir():
            return [Step(self.name, "global", "ok", f"plugin prezent in {dest}")]
        return [Step(self.name, "status", "skipped", "nu e instalat in Antigravity")]
