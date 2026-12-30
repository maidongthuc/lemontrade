"""Server MCP: đọc mcp.json, giữ kết nối trong lúc app mở, đưa tool của chúng cho agent.

~/.config/lemontrade/mcp.json có cùng dạng với Claude Code, Cursor...:
    {"mcpServers": {
        "files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/notes"], "env": {...}},
        "docs":  {"type": "http", "url": "https://docs.langchain.com/mcp", "headers": {"Authorization": "Bearer ${MY_TOKEN}"}}
    }}
${TEN_BIEN} được thay bằng biến môi trường. "disabled": true để tạm tắt. Chưa hỗ trợ server bắt đăng nhập OAuth.

Tài liệu: docs-offline/python/deepagents/code/mcp-tools.md
"""

import asyncio
import json
import os
import re
import shlex
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.sessions import create_session
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import AudioContent, CallToolResult, TextContent

from lemontrade.auth import CONFIG_DIR

MCP_FILE = CONFIG_DIR / "mcp.json"
LOG_DIR = CONFIG_DIR / "mcp-logs"  # những gì server stdio in ra stderr
CONNECT_SECONDS = 60  # npx, uvx lần đầu còn phải tải gói về
MAX_RESULT = 60_000  # chữ, cho mỗi lần gọi tool
NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")

Approve = Callable[[str, str, dict], Awaitable[bool]]  # (server, tool, tham số) -> có được chạy không


class McpError(Exception):
    """Lỗi hiện được cho người dùng."""


# ---------- file cấu hình ----------
def read_file() -> dict:
    try:
        data = json.loads(MCP_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"mcpServers": {}}
    except (OSError, ValueError) as err:
        raise McpError(f"Cannot read {MCP_FILE}: {err}") from err
    servers = data.setdefault("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict) or not all(isinstance(config, dict) for config in servers.values()):
        raise McpError(f'{MCP_FILE} must look like {{"mcpServers": {{"name": {{...}}}}}}')
    if bad := [name for name in servers if not NAME.fullmatch(name)]:
        raise McpError(f"Server name {bad[0]!r} in {MCP_FILE}: use up to 32 letters, digits, - and _")
    return data


def write_file(data: dict) -> None:
    """Chỉ chủ máy đọc được, vì có thể chứa token."""
    MCP_FILE.parent.mkdir(parents=True, exist_ok=True)
    draft = MCP_FILE.with_suffix(".tmp")
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)
    draft.replace(MCP_FILE)


def parse_line(line: str) -> tuple[str, dict]:
    """Dòng người dùng gõ khi thêm server: "tên URL" hoặc "tên lệnh tham-số..."."""
    try:
        name, target, *args = shlex.split(line)
    except ValueError:
        raise McpError("Type a name, then a URL or a command.") from None
    if not NAME.fullmatch(name):
        raise McpError("The name can have up to 32 letters, digits, - and _")
    if target.startswith(("http://", "https://")):
        if args:
            raise McpError("Nothing can follow the URL. Put headers in mcp.json.")
        return name, {"type": "http", "url": target}
    return name, {"command": target, "args": args}


def expand(value):
    """Thay ${BIEN} trong chữ, kể cả nằm trong danh sách hay dict."""
    if isinstance(value, dict):
        return {key: expand(item) for key, item in value.items()}
    if isinstance(value, list):
        return [expand(item) for item in value]
    if not isinstance(value, str):
        return value

    def find(match: re.Match) -> str:
        if match[1] not in os.environ:
            raise McpError(f"Environment variable {match[1]} is not set.")
        return os.environ[match[1]]

    return re.sub(r"\$\{(\w+)\}", find, value)


def _reason(err: BaseException) -> str:
    while isinstance(err, BaseExceptionGroup):  # thư viện mcp gói lỗi thật vào trong nhóm
        err = err.exceptions[0]
    if isinstance(err, httpx.HTTPStatusError):
        code = err.response.status_code
        if code in (401, 403):
            return f"The server refused the connection ({code}). It needs a token in headers; OAuth sign-in is not supported."
        return f"The server answered with status {code}."
    if isinstance(err, TimeoutError):
        return f"No answer within {CONNECT_SECONDS} seconds."
    if isinstance(err, FileNotFoundError):
        return f"Command not found: {err.filename}"
    return str(err) or type(err).__name__


# ---------- kết nối ----------
class Server:
    """Một server. Kết nối được mở và đóng trong cùng một task, thư viện mcp bắt buộc như vậy."""

    def __init__(self, name: str, config: dict, approve: Approve, changed: Callable[[], None]) -> None:
        self.name, self.config = name, config
        self.status, self.error = "connecting", ""  # connecting, ready, error, off
        self.tools: dict[str, BaseTool] = {}  # tên gốc của tool -> tool đưa cho agent
        self._approve, self._changed = approve, changed
        self._settled, self._stop = asyncio.Event(), asyncio.Event()
        if config.get("disabled"):
            self.status = "off"
            self._settled.set()
            self._task = None
        else:
            self._task = asyncio.create_task(self._run())

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[ClientSession]:
        config = expand(self.config)
        if url := config.get("url"):
            kind = "sse" if (config.get("type") or config.get("transport")) == "sse" else "streamable_http"
            async with create_session({"transport": kind, "url": url, "headers": config.get("headers")}) as session:
                yield session
        elif command := config.get("command"):
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOG_DIR / f"{self.name}.log", "w", encoding="utf-8") as log:  # in thẳng ra terminal thì hỏng giao diện
                server = StdioServerParameters(command=command, args=config.get("args") or [], env=config.get("env"), cwd=config.get("cwd"))
                async with stdio_client(server, errlog=log) as streams, ClientSession(*streams) as session:
                    yield session
        else:
            raise McpError('The server needs a "command" or a "url".')

    async def _run(self) -> None:
        try:
            async with self._open() as session:
                async with asyncio.timeout(CONNECT_SECONDS):
                    await session.initialize()
                    tools = await load_mcp_tools(session, server_name=self.name, tool_interceptors=[self._call])
                self.tools = {tool.name: tool for tool in tools}
                self._rename()
                self.status = "ready"
                self._settled.set()
                self._changed()
                await self._stop.wait()
        except Exception as err:  # lệnh không có, server chết, sai địa chỉ, sai token...
            if not self._stop.is_set():
                self.status, self.error, self.tools = "error", _reason(err), {}
        finally:
            self._settled.set()
            self._changed()

    def _rename(self) -> None:
        """OpenAI chỉ nhận tên có chữ, số, _ và -, tối đa 64 ký tự. Thêm tên server để các server không trùng tên nhau."""
        used = set()
        for original, tool in self.tools.items():
            base = re.sub(r"[^A-Za-z0-9_-]", "_", f"{self.name}__{original}")
            name, number = base[:64], 2
            while name in used:
                name, number = f"{base[:60]}_{number}", number + 1
            used.add(name)
            tool.name = name
            tool.args_schema.setdefault("properties", {})  # OpenAI từ chối tool không tham số mà thiếu phần này

    async def _call(self, request, run) -> CallToolResult:
        """Chạy quanh mỗi lần gọi tool: hỏi người dùng, và đưa mọi lỗi về cho model thay vì làm hỏng câu trả lời."""

        def failed(text: str) -> CallToolResult:
            return CallToolResult(content=[TextContent(type="text", text=text)], isError=True)

        if not await self._approve(self.name, request.name, request.args):
            return failed("The user did not allow this call. Do not try it again unless they ask.")
        try:
            result = await run(request)
        except Exception as err:
            return failed(f"The tool call failed: {_reason(err)} It may or may not have taken effect. "
                          "If the server stopped, the user can reconnect it with /mcp.")  # fmt: skip
        left, content = MAX_RESULT, []
        for part in result.content:
            if isinstance(part, AudioContent):
                part = TextContent(type="text", text="[audio, cannot be shown here]")
            if isinstance(part, TextContent):
                if len(part.text) > left:
                    part = TextContent(type="text", text=f"{part.text[:left]}\n[cut: the result was too long]")
                left -= min(left, len(part.text))
            content.append(part)
        return result.model_copy(update={"content": content})

    async def settled(self) -> None:
        await self._settled.wait()

    async def close(self) -> None:
        self._stop.set()
        if self._task:
            if self.status == "connecting":
                self._task.cancel()
            await asyncio.wait([self._task], timeout=5)
            if not self._task.done():
                self._task.cancel()


class Mcp:
    """Mọi server của người dùng."""

    def __init__(self, approve: Approve, changed: Callable[[], None]) -> None:
        self.servers: dict[str, Server] = {}
        self._approve, self._changed = approve, changed

    async def reload(self) -> None:
        """Đọc lại mcp.json và kết nối lại từ đầu."""
        configs = read_file()["mcpServers"]
        await self.close()
        self.servers = {name: self._start(name, config) for name, config in configs.items()}
        self._changed()

    def _start(self, name: str, config: dict) -> Server:
        return Server(name, config, self._approve, self._changed)

    def add(self, line: str) -> str:
        name, config = parse_line(line)
        data = read_file()
        if name in data["mcpServers"]:
            raise McpError(f"There is already a server named {name}.")
        data["mcpServers"][name] = config
        write_file(data)
        self.servers[name] = self._start(name, config)
        self._changed()
        return name

    async def remove(self, name: str) -> None:
        data = read_file()
        data["mcpServers"].pop(name, None)
        write_file(data)
        if server := self.servers.pop(name, None):
            await server.close()
        self._changed()

    @property
    def connecting(self) -> bool:
        return any(server.status == "connecting" for server in self.servers.values())

    async def tools(self) -> list[BaseTool]:
        """Tool của các server đã kết nối. Chờ server nào còn đang kết nối."""
        await asyncio.gather(*(server.settled() for server in self.servers.values()))
        return [tool for server in self.servers.values() for tool in server.tools.values()]

    async def close(self) -> None:
        await asyncio.gather(*(server.close() for server in self.servers.values()))
        self.servers = {}
