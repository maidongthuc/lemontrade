"""MCP: server thử thật (stdio và HTTP), model giả."""

import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from textual.widgets import Input, OptionList

from lemontrade import app as ui, mcp
from test_app import fake, last_answer, sign_in, until  # noqa: F401

SCRIPT = str(Path(__file__).with_name("mcp_server.py"))
LOCAL = {"command": sys.executable, "args": [SCRIPT], "env": {"SECRET": "${LEMON_TEST_SECRET}"}}


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("LEMON_TEST_SECRET", "s3cret")


def outputs(fake) -> str:
    return json.dumps([i for i in fake.asked[-1]["input"] if i.get("type") == "function_call_output"], ensure_ascii=False)


async def send(app, pilot, text="hi"):
    app.query_one(ui.Prompt).text = text
    await pilot.press("enter")


async def ready(app, pilot):
    await until(pilot, lambda: app.model and app.mcp.servers and not app.mcp.connecting)


async def test_ask_allow_deny_and_remember(fake):
    sign_in(fake)
    mcp.write_file({"mcpServers": {"t": LOCAL}})
    assert mcp.MCP_FILE.stat().st_mode & 0o777 == 0o600
    fake.call = ("t__add", {"a": 2, "b": 3})
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await ready(app, pilot)
        assert app.mcp.servers["t"].tools["who.am/i"].name == "t__who_am_i"
        await send(app, pilot)
        await until(pilot, lambda: isinstance(app.screen, ui.ApproveScreen))
        await pilot.press("enter")  # mặc định là từ chối
        await until(pilot, lambda: not app.busy)
        assert "did not allow" in outputs(fake) and "sum=" not in outputs(fake)
        names = [t.get("name") for t in fake.asked[0]["tools"]]
        assert "t__add" in names and "web_search" in [t["type"] for t in fake.asked[0]["tools"]]

        await pilot.press("ctrl+n")
        await send(app, pilot)
        await until(pilot, lambda: isinstance(app.screen, ui.ApproveScreen))
        await pilot.press("up", "enter")  # luôn cho phép
        await until(pilot, lambda: not app.busy)
        assert "sum=5 calls=1" in outputs(fake) and last_answer(app) == "Xin **chào** bạn"
        assert ui.load_config() == {"model": "gpt-a", "allowed_tools": ["t/add"]}

        await pilot.press("ctrl+n")
        await send(app, pilot)
        await until(pilot, lambda: app.conversation and not app.busy)
        assert "calls=2" in outputs(fake)  # không hỏi nữa, và vẫn là cùng một tiến trình
        assert "rác" in (mcp.LOG_DIR / "t.log").read_text()


async def test_errors_reach_the_model(fake):
    sign_in(fake)
    mcp.write_file({"mcpServers": {"t": LOCAL}})
    ui.save_config(allowed_tools=["t/broken", "t/die", "t/who.am/i"])
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await ready(app, pilot)
        for name, expected in [("t__who_am_i", "s3cret"), ("t__broken", "boom"), ("t__die", "may or may not"), ("t__broken", "may or may not")]:
            await pilot.press("ctrl+n")
            fake.call = (name, {})
            await send(app, pilot)
            await until(pilot, lambda: app.conversation and not app.busy)
            assert expected in outputs(fake), name
            assert last_answer(app) == "Xin **chào** bạn"


async def test_stop_during_tool_is_remembered(fake):
    sign_in(fake)
    mcp.write_file({"mcpServers": {"t": LOCAL}})
    ui.save_config(allowed_tools=["t/slow"])
    fake.call = ("t__slow", {})
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await ready(app, pilot)
        await send(app, pilot)
        await until(pilot, lambda: any("slow" in str(s.render()) for s in app.query(".steps")))
        await pilot.press("escape")
        await until(pilot, lambda: not app.busy)
        assert [m.type for m in app.conversation.messages] == ["human", "ai", "tool"]
        await send(app, pilot, "again")
        await until(pilot, lambda: not app.busy and len(app.conversation.messages) == 5)
        assert "Stopped by the user" in outputs(fake)


async def test_screen_add_http_and_remove(fake):
    sign_in(fake)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    web = subprocess.Popen([sys.executable, SCRIPT, str(port)], stderr=subprocess.DEVNULL, env={**os.environ, "SECRET": "x"})
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
        app = ui.LemonTrade(fake.session)
        async with app.run_test(size=(100, 40)) as pilot:
            await until(pilot, lambda: app.model)
            for name, line, status in [("web", f"web http://127.0.0.1:{port}/mcp", "ready"), ("bad", "bad no-such-command-x", "error"),
                                       ("gone", "gone http://127.0.0.1:1/mcp", "error")]:  # fmt: skip
                await app.command("/mcp")
                await until(pilot, lambda: isinstance(app.screen, ui.McpScreen) and app.screen.query_one(OptionList).option_count)
                menu = app.screen.query_one(OptionList)
                menu.highlighted = menu.get_option_index("add")
                await pilot.press("enter")
                app.screen.query_one("#add", Input).value = line
                await pilot.press("enter")
                await until(pilot, lambda n=name: n in app.mcp.servers and not app.mcp.connecting)
                assert app.mcp.servers[name].status == status, app.mcp.servers[name].error
                await pilot.press("escape")
            assert "not found" in app.mcp.servers["bad"].error
            assert set(mcp.read_file()["mcpServers"]) == {"web", "bad", "gone"}

            await app.command("/mcp")
            await pilot.pause()
            await pilot.press("enter", "enter")  # vào web, bật "always allow" cho tool đầu
            assert app.allowed == {"web/add"}
            menu = app.screen.query_one(OptionList)
            menu.highlighted = menu.get_option_index("remove")
            await pilot.press("enter")
            assert "web" in app.mcp.servers
            await pilot.press("enter")
            await until(pilot, lambda: "web" not in app.mcp.servers)
            assert "web" not in mcp.read_file()["mcpServers"] and app.allowed == set()
    finally:
        web.kill()


async def test_broken_file_is_reported_and_kept(fake):
    sign_in(fake)
    mcp.MCP_FILE.write_text("{oops")
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: app.model)
        with pytest.raises(mcp.McpError):
            app.mcp.add("a https://x.y")
        assert mcp.MCP_FILE.read_text() == "{oops"


def test_parse_and_expand():
    assert mcp.parse_line("d https://x.y/mcp") == ("d", {"type": "http", "url": "https://x.y/mcp"})
    assert mcp.parse_line("f npx -y 'a b'") == ("f", {"command": "npx", "args": ["-y", "a b"]})
    for bad in ("", "one", "a.b https://x", "d https://x extra"):
        with pytest.raises(mcp.McpError):
            mcp.parse_line(bad)
    assert mcp.expand({"h": ["Bearer ${LEMON_TEST_SECRET}"]}) == {"h": ["Bearer s3cret"]}
    with pytest.raises(mcp.McpError):
        mcp.expand("${LEMON_NOT_SET}")
