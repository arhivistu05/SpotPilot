"""Registrul de adaptoare multi-harness pentru Spotpilot."""

from .antigravity import AntigravityHarness
from .base import DEFAULT_SOURCE, Capabilities, Ctx, Harness, Step
from .claude import ClaudeHarness
from .codex import CodexHarness, OpencodeHarness

REGISTRY: dict[str, Harness] = {
    "antigravity": AntigravityHarness(),
    "claude": ClaudeHarness(),
    "codex": CodexHarness(),
    "opencode": OpencodeHarness(),
}

TARGETS = tuple(REGISTRY.keys())

__all__ = ["Capabilities", "Ctx", "DEFAULT_SOURCE", "Harness", "REGISTRY", "Step", "TARGETS"]
