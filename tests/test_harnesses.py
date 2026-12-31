"""Teste pentru plugin/skills si adaptoarele de harness (Antigravity, Claude, Codex, opencode)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from spotpilot import install, skills
from spotpilot.harnesses.base import Ctx

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_bundled_skill_and_commands_present() -> None:
    text = skills.bundled_skill_text()
    assert "name: spotpilot" in text
    cmds = dict(skills.bundled_commands())
    assert "spotpilot-connect.md" in cmds
    assert "spotpilot-disconnect.md" in cmds
    assert "spotpilot-cover.md" in cmds
    assert "spotpilot-dashboard.md" in cmds
    assert "spotpilot-playlist.md" in cmds


def test_plugin_manifests_valid() -> None:
    plugin_dir = REPO_ROOT / "plugins" / "spotpilot"
    manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "spotpilot"
    assert len(manifest["suggestedPrompts"]) == 3
    # Antigravity allows only known top-level fields in plugin.json
    allowed = {
        "name", "displayName", "version", "description", "author",
        "homepage", "repository", "logo", "suggestedPrompts", "disabled",
    }
    assert set(manifest.keys()).issubset(allowed)


def test_harnesses_install_and_uninstall_in_temp_home(tmp_path) -> None:
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    home.mkdir()
    proj.mkdir()

    calls: list[list[str]] = []

    def fake_run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
        calls.append(cmd)
        return 0, "ok"

    ctx = Ctx(
        home=home,
        project_dir=proj,
        python=sys.executable,
        source=str(REPO_ROOT),
        run=fake_run,
        which=lambda name: None,  # testeaza fallback-ul curat fara CLI extern
    )

    steps = install.install(targets=["antigravity", "codex", "opencode"], scope="global", ctx=ctx)
    assert any(s.target == "antigravity" and s.status == "ok" for s in steps)
    assert (home / ".gemini" / "config" / "plugins" / "spotpilot" / "plugin.json").is_file()
    assert (home / ".agents" / "skills" / "spotpilot" / "SKILL.md").is_file()
    assert (home / ".config" / "opencode" / "opencode.json").is_file()

    opencode_cfg = json.loads((home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert "spotpilot" in opencode_cfg["mcp"]

    un_steps = install.uninstall(targets=["antigravity", "codex", "opencode"], scope="all", ctx=ctx)
    assert any(s.status == "ok" for s in un_steps)
    assert not (home / ".gemini" / "config" / "plugins" / "spotpilot").exists()
    assert not (home / ".agents" / "skills" / "spotpilot").exists()
