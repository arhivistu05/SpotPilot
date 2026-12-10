"""Adaptor Claude Code: marketplace + plugin sau server MCP."""

from __future__ import annotations

from pathlib import Path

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


def _claude_scope(scope: str) -> str:
    return "user" if normalize_scope(scope) == "global" else "local"


class ClaudeHarness(Harness):
    name = "claude"
    cli = "claude"
    capabilities = Capabilities(
        scopes=("global", "project"),
        needs_restart=True,
        notes="global = scope user; project/local = folderul curent",
    )

    def _cwd(self, ctx: Ctx, scope: str) -> Path | None:
        return ctx.project_dir if normalize_scope(scope) == "local" else None

    def install(self, ctx: Ctx, scope: str) -> list[Step]:
        norm = self.check_scope(scope)
        if not self.cli_present(ctx):
            return [Step(self.name, "install", "skipped", "CLI-ul 'claude' nu este in PATH")]
        cscope = _claude_scope(norm)
        cwd = self._cwd(ctx, norm)
        steps: list[Step] = []

        if ctx.include_skills:
            code, out = ctx.run(["claude", "plugin", "marketplace", "add", ctx.source, "--scope", cscope], cwd)
            steps.append(step_from_result(self.name, f"marketplace add ({norm})", code, out))
            needle = f"{ctx.plugin}@{ctx.marketplace}"
            code, out = ctx.run(["claude", "plugin", "install", needle, "--scope", cscope, "-y"], cwd)
            steps.append(step_from_result(self.name, f"plugin install ({norm})", code, out))
            if code == 0 or "already" in out.lower():
                self.record(ctx, norm, {"kind": "plugin", "scope": cscope, "needle": needle})
        elif ctx.include_mcp:
            code, out = ctx.run(["claude", "mcp", "add", "--scope", cscope, PLUGIN, "--", *server_command(ctx.python)], cwd)
            steps.append(step_from_result(self.name, f"mcp add ({norm})", code, out))
            if code == 0 or "already" in out.lower():
                self.record(ctx, norm, {"kind": "mcp", "scope": cscope, "name": PLUGIN})

        steps.append(Step(self.name, "restart", "ok", "reporneste Claude Code ca sa incarce pluginul/MCP-ul"))
        return steps

    def uninstall(self, ctx: Ctx, scope: str = "all") -> list[Step]:
        if not self.cli_present(ctx):
            return [Step(self.name, "uninstall", "skipped", "CLI-ul 'claude' nu este in PATH")]
        steps: list[Step] = []
        for sc in self.expand(scope):
            cscope = _claude_scope(sc)
            cwd = self._cwd(ctx, sc)
            needle = f"{ctx.plugin}@{ctx.marketplace}"
            code, out = ctx.run(["claude", "plugin", "uninstall", needle, "--scope", cscope, "-y"], cwd)
            steps.append(cleanup_step(self.name, f"plugin uninstall ({sc})", code, out))
            code, out = ctx.run(["claude", "mcp", "remove", PLUGIN, "--scope", cscope], cwd)
            steps.append(cleanup_step(self.name, f"mcp remove ({sc})", code, out))
            self.forget(ctx, sc)
        return steps

    def doctor(self, ctx: Ctx) -> list[Step]:
        if not self.cli_present(ctx):
            return [Step(self.name, "status", "skipped", "CLI-ul 'claude' nu este in PATH")]
        code, out = ctx.run(["claude", "plugin", "list"], None)
        if code == 0 and ctx.plugin in out:
            return [Step(self.name, "global", "ok", "plugin prezent in 'claude plugin list'")]
        code2, out2 = ctx.run(["claude", "mcp", "list"], None)
        if code2 == 0 and PLUGIN in out2:
            return [Step(self.name, "global", "ok", "MCP prezent in 'claude mcp list'")]
        return [Step(self.name, "status", "skipped", "nu e instalat in Claude Code")]
