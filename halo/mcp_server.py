"""Halo as a tool for any agent that speaks MCP (Claude Code, Claude Desktop, Codex, your own)."""
from __future__ import annotations

import asyncio

from mcp.server.fastmcp import FastMCP

from halo import cli, cursor

server = FastMCP("halo")


@server.tool()
async def use_mac(task: str) -> str:
    """Do something on the user's Mac with the real mouse and keyboard: open apps, click, type, read a page, move windows.
    Give the whole job in plain words, as the user said it. It takes over the pointer while it works, so only call it for
    something the user asked for. Sending, buying and deleting wait for the user's own click in a box on screen."""
    return await asyncio.to_thread(cli.do, task)


@server.tool()
async def halo_status() -> str:
    """Is Halo ready to work? If not, what the user still has to switch on."""
    return "Ready." if not (wrong := cli.problems()) else " ".join(wrong)


def main() -> None:
    cursor.build()
    server.run()
