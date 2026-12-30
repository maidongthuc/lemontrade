"""Server MCP nhỏ để thử. python mcp_server.py [cổng]: có cổng thì chạy HTTP, không thì stdio."""

import os
import sys
import time

from mcp.server.fastmcp import FastMCP

server = FastMCP("test", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000)
print("rác ở stderr", file=sys.stderr)
calls = 0


@server.tool()
def add(a: int, b: int) -> str:
    """Add two numbers."""
    global calls
    calls += 1
    return f"sum={a + b} calls={calls}"


@server.tool(name="who.am/i")
def odd_name() -> str:
    """Return the secret from the environment."""
    return os.environ.get("SECRET", "none")


@server.tool()
def broken() -> str:
    """Always fails."""
    raise ValueError("boom")


@server.tool()
def die() -> str:
    """Stop the server."""
    os._exit(1)


@server.tool()
def slow() -> str:
    """Take a long time."""
    time.sleep(3)
    return "done"


server.run("streamable-http" if len(sys.argv) > 1 else "stdio")
