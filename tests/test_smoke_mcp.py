"""Smoke test end-to-end pentru serverul MCP (stdio) si CLI-ul spotpilot."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def test_mcp_stdio_handshake_and_tools_list(tmp_path) -> None:
    env = dict(os.environ)
    env["SPOTPILOT_HOME"] = str(tmp_path / "mcp_home")
    env["SPOTPILOT_DISABLE_KEYRING"] = "1"

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "spotpilot.mcp_server"],
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_res = await session.list_tools()
                tool_names = {t.name for t in tools_res.tools}
                for expected in (
                    "auth_status",
                    "spotify_login",
                    "spotify_disconnect",
                    "whoami",
                    "list_playlists",
                    "get_playlist",
                    "liked_tracks",
                    "search_spotify",
                    "get_album",
                    "get_artist",
                    "identify_cover",
                    "compare_covers",
                    "generate_dashboard",
                    "create_playlist",
                    "add_tracks",
                    "remove_tracks",
                ):
                    assert expected in tool_names

                call_res = await session.call_tool("auth_status", {})
                payload = json.loads(call_res.content[0].text)
                assert payload["logged_in"] is False

    anyio.run(_run)


def test_cli_entrypoint_auth_status_and_doctor(tmp_path) -> None:
    env = dict(os.environ)
    env["SPOTPILOT_HOME"] = str(tmp_path / "cli_home")
    env["SPOTPILOT_DISABLE_KEYRING"] = "1"

    st = subprocess.run(
        [sys.executable, "-m", "spotpilot.cli", "auth-status"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
    )
    assert st.returncode == 0
    assert json.loads(st.stdout)["logged_in"] is False

    doc = subprocess.run(
        [sys.executable, "-m", "spotpilot.cli", "doctor"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
    )
    assert doc.returncode == 0
    assert "steps" in json.loads(doc.stdout)
