"""Resurse interne: skill-uri si comenzi impachetate in pachetul spotpilot."""

from __future__ import annotations

import shutil
from importlib import resources
from pathlib import Path

PLUGIN_NAME = "spotpilot"


def data_root() -> Path:
    return Path(str(resources.files("spotpilot").joinpath("data")))


def bundled_skill_text() -> str:
    return (data_root() / "SKILL.md").read_text(encoding="utf-8")


def bundled_commands() -> list[tuple[str, str]]:
    cmd_dir = data_root() / "commands"
    if not cmd_dir.is_dir():
        return []
    return [
        (p.name, p.read_text(encoding="utf-8"))
        for p in sorted(cmd_dir.glob("*.md"))
    ]


def copy_commands_to(target_dir: Path) -> list[Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, content in bundled_commands():
        dest = target_dir / name
        dest.write_text(content, encoding="utf-8")
        written.append(dest)
    return written


def install_skill_tree(target_skill_dir: Path) -> Path:
    target_skill_dir.mkdir(parents=True, exist_ok=True)
    (target_skill_dir / "SKILL.md").write_text(bundled_skill_text(), encoding="utf-8")
    extra = data_root() / "skills"
    if extra.is_dir():
        for sub in extra.iterdir():
            if sub.is_dir():
                shutil.copytree(sub, target_skill_dir / sub.name, dirs_exist_ok=True)
    return target_skill_dir
