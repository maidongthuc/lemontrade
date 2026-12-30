"""Chạy app thật với một máy chủ OpenAI giả ở localhost. Không dùng tài khoản hay mạng thật."""

import asyncio
import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from langchain_openai.chat_models import codex as library
from textual.widgets import Input, Markdown, OptionList, Static

from lemontrade import agent, app as ui, auth, clipboard, mcp


def jwt(**claims) -> str:
    return "x." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".x"


ID_TOKEN = jwt(email="a@example.com", **{auth.oauth.CHATGPT_AUTH_CLAIMS_NAMESPACE: {"chatgpt_account_id": "acc", "chatgpt_plan_type": "plus"}})


class Fake:
    """Những gì OpenAI giả đã nhận, và cách nó trả lời."""

    def __init__(self):
        self.asked, self.tokens, self.revoked = [], [], []
        self.valid = "access-1"
        self.limit = self.slow = self.refresh_dead = False
        self.polls = 0


@pytest.fixture
def fake(monkeypatch, tmp_path):
    state = Fake()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # /models
            if self.headers["Authorization"] != f"Bearer {state.valid}":
                return self.send(401, {"error": {"message": "bad token"}})
            self.send(200, {"models": [{"slug": "gpt-b", "priority": 2, "visibility": "list"}, {"slug": "secret", "visibility": "hide"},
                                       {"slug": "gpt-a", "priority": 1, "visibility": "list"}]})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
            data = json.loads(raw) if raw.startswith("{") else {k: v[0] for k, v in parse_qs(raw).items()}
            if self.path == "/token":
                state.tokens.append(data)
                if data["grant_type"] == "refresh_token":
                    if state.refresh_dead:
                        return self.send(400, {"error": "invalid_grant"})
                    state.valid = "access-2"
                    return self.send(200, {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 3600})
                return self.send(200, {"access_token": state.valid, "refresh_token": "refresh-1", "expires_in": 3600, "id_token": ID_TOKEN})
            if self.path == "/revoke":
                state.revoked.append(data)
                return self.send(200, {})
            if self.path == "/usercode":
                return self.send(200, {"user_code": "ABCD-1234", "device_auth_id": "dev", "interval": 1})
            if self.path == "/poll":
                state.polls += 1
                if state.polls < 2:
                    return self.send(403, {"error": {"code": "deviceauth_authorization_pending"}})
                return self.send(200, {"authorization_code": "device-code", "code_verifier": "v"})
            # /responses
            if self.headers["Authorization"] != f"Bearer {state.valid}":
                return self.send(401, {"error": {"message": "bad token"}})
            if state.limit:
                return self.send(429, {"error": {"type": "usage_limit_reached", "resets_in_seconds": 600}})
            state.asked.append(data)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            base = {"id": "r1", "object": "response", "created_at": 1, "model": data["model"], "parallel_tool_calls": True,
                    "tool_choice": "auto", "tools": [], "output": []}
            search = {"id": "ws1", "type": "web_search_call", "status": "completed", "action": {"type": "search", "query": "giá [vàng]"}}
            words = ["Xin ", "**chào** ", "bạn"]
            item = {"id": "m1", "type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": "".join(words), "annotations": []}]}
            part = {"item_id": "m1", "output_index": 1, "content_index": 0}
            events = [{"type": "response.created", "response": {**base, "status": "in_progress"}},
                      {"type": "response.output_item.done", "output_index": 0, "item": search},
                      {"type": "response.output_item.added", "output_index": 1, "item": {**item, "content": [], "status": "in_progress"}},
                      {"type": "response.content_part.added", **part, "part": {"type": "output_text", "text": "", "annotations": []}},
                      *({"type": "response.output_text.delta", **part, "delta": w, "logprobs": []} for w in words),
                      {"type": "response.output_item.done", "output_index": 1, "item": item},
                      {"type": "response.completed", "response": {**base, "status": "completed", "output": [search, item]}}]
            if state.call and not any(i.get("type") == "function_call_output" for i in data["input"]):
                call = {"id": "fc1", "type": "function_call", "call_id": "c1", "name": state.call[0],
                        "arguments": json.dumps(state.call[1]), "status": "completed"}
                events = [events[0], {"type": "response.output_item.added", "output_index": 0, "item": {**call, "arguments": ""}},
                          {"type": "response.function_call_arguments.delta", "item_id": "fc1", "output_index": 0, "delta": call["arguments"]},
                          {"type": "response.output_item.done", "output_index": 0, "item": call},
                          {"type": "response.completed", "response": {**base, "status": "completed", "output": [call]}}]
            try:
                for n, event in enumerate(events):
                    self.wfile.write(f"event: {event['type']}\ndata: {json.dumps({**event, 'sequence_number': n})}\n\n".encode())
                    self.wfile.flush()
                    if state.slow and event["type"] == "response.output_text.delta":
                        time.sleep(1.5)
            except OSError:  # app đã ngắt
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    for name, path in {"TOKEN_URL": "token", "REVOKE_URL": "revoke", "CODE_URL": "usercode", "POLL_URL": "poll"}.items():
        monkeypatch.setattr(auth, name, f"{url}/{path}")
    monkeypatch.setattr(library, "CHATGPT_CODEX_BASE_URL", url)
    monkeypatch.setattr(ui, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(ui, "CONFIG_FILE", tmp_path / "config.json")
    state.opened, state.copied = [], []
    monkeypatch.setattr(clipboard, "copy", lambda text: state.copied.append(text) or True)
    monkeypatch.setattr(ui.LemonTrade, "open_url", lambda self, url, **_: state.opened.append(url))
    monkeypatch.setattr(mcp, "MCP_FILE", tmp_path / "mcp.json")
    monkeypatch.setattr(mcp, "LOG_DIR", tmp_path / "logs")
    state.call = None  # (tên tool, tham số): lần tới model gọi tool này
    state.session = auth.Session(tmp_path / "auth.json")
    yield state
    server.shutdown()


def sign_in(fake) -> None:
    fake.session.save(auth._read_token({"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600, "id_token": ID_TOKEN}))


async def pick(app, pilot, name):
    menu = app.screen.query_one("#actions", OptionList)
    menu.highlighted = menu.get_option_index(name)
    await pilot.press("enter")
    await pilot.pause()


async def until(pilot, check):
    for _ in range(200):
        await pilot.pause(0.05)
        if check():
            return
    raise AssertionError("quá lâu")


def last_answer(app) -> str:
    return list(app.query("#chat Markdown").results(Markdown))[-1].source


def users(request) -> list:
    return [m["content"] for m in request["input"] if m.get("role") == "user"]


async def test_browser_login_then_chat(fake):
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        await pick(app, pilot, "link")
        await until(pilot, lambda: fake.opened)
        state = parse_qs(urlsplit(fake.opened[0]).query)["state"][0]
        async with httpx.AsyncClient() as browser:
            assert (await browser.get("http://localhost:1455/auth/callback?code=c&state=wrong")).status_code == 400
            assert (await browser.get(f"http://localhost:1455/auth/callback?code=c&state={state}")).status_code == 200
        await until(pilot, lambda: app.model == "gpt-a" and not isinstance(app.screen, ui.LoginScreen))
        assert fake.session.path.stat().st_mode & 0o777 == 0o600
        await until(pilot, lambda: "gpt-a · plus" in str(app.query_one("#model", Static).render()))

        await pilot.press("h", "i", "ctrl+j", "x", "enter")
        await until(pilot, lambda: not app.busy and app.conversation and len(app.conversation.messages) == 2)
        assert last_answer(app) == "Xin **chào** bạn"
        await pilot.press("y", "enter")
        await until(pilot, lambda: not app.busy and len(app.conversation.messages) == 4)
        assert "hi\\nx" in json.dumps(users(fake.asked[1])) and len(users(fake.asked[1])) == 2
        assert fake.asked[0]["input"][0]["role"] == "developer"
        assert fake.asked[0]["tools"] == [{"type": "web_search", "external_web_access": True}]
        assert str(list(app.query(".steps"))[-1].render()) == "Searched: giá [vàng]"
        assert any(item["type"] == "web_search_call" for item in fake.asked[1]["input"])  # câu sau vẫn biết đã tìm gì


def test_describe_search():
    assert agent.describe_search({"action": {"type": "search", "queries": ["a", "b"]}}) == "Searched: a · b"
    assert agent.describe_search({"action": {"type": "open_page", "url": "https://x.y"}}) == "Read: https://x.y"
    assert agent.describe_search({"action": {"type": "open_page"}}) == ""


async def test_pasted_address_and_code_login(fake):
    busy = await asyncio.start_server(lambda r, w: w.close(), "localhost", auth.LINK_PORT)
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        await pick(app, pilot, "link")
        await until(pilot, lambda: fake.opened)
        state = parse_qs(urlsplit(fake.opened[0]).query)["state"][0]
        box = app.screen.query_one("#address", Input)
        box.value = f"http://localhost:1455/auth/callback?code=c&state={state}"
        box.focus()
        await pilot.press("enter")
        await until(pilot, lambda: fake.session.signed_in and app.model)
        busy.close()

        await app.command("/logout")
        assert fake.revoked and not fake.session.signed_in
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        await pick(app, pilot, "code")
        await until(pilot, lambda: "ABCD-1234" in str(app.screen.query_one("#target", Static).render()))
        await until(pilot, lambda: fake.session.signed_in)
        assert fake.tokens[-1]["code"] == "device-code"


async def test_cancel_login_frees_port(fake):
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        for n in (1, 2):
            await pick(app, pilot, "link")
            await until(pilot, lambda n=n: len(fake.opened) == n)
            assert "in use" not in str(app.screen.query_one("#info", Static).render())
            await pilot.press("escape")
            await until(pilot, lambda: app.screen.query_one("#actions", OptionList).option_count == 3)


async def test_stop_keeps_partial_and_new_clears(fake):
    sign_in(fake)
    fake.slow = True
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: app.model)
        await pilot.press("a", "enter")
        await until(pilot, lambda: "Xin" in last_answer(app))
        await pilot.press("escape")
        await until(pilot, lambda: not app.busy)
        assert [m.type for m in app.conversation.messages] == ["human", "ai"]
        assert app.query("#chat .note")
        await pilot.press("b", "enter")
        await until(pilot, lambda: app.busy and "Xin" in last_answer(app))
        await pilot.press("ctrl+n")
        await until(pilot, lambda: not app.busy)
        assert app.conversation is None and len(app.query("#chat > *")) == 1


async def test_refused_token_is_renewed_and_account_kept(fake):
    sign_in(fake)
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: app.model)
        fake.valid = "none"
        await pilot.press("a", "enter")
        await until(pilot, lambda: not app.busy and app.conversation.messages)
        assert last_answer(app) == "Xin **chào** bạn"
        token = fake.session.get_token()
        assert (token.refresh_token, token.account_id, token.plan_type) == ("refresh-2", "acc", "plus")

        fake.valid, fake.refresh_dead = "none", True  # bị thu hồi: quay về màn hình đăng nhập
        await pilot.press("b", "enter")
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        assert not fake.session.signed_in and len(app.conversation.messages) == 2


async def test_limit_and_model_choice(fake):
    sign_in(fake)
    fake.limit = True
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: app.model)
        await pilot.press("a", "enter")
        await until(pilot, lambda: app.query("#chat .error"))
        assert "10 min" in str(app.query_one("#chat .error", Static).render())
        assert app.conversation.messages == []
        await pilot.press(*"/model", "enter")
        await until(pilot, lambda: isinstance(app.screen, ui.ModelScreen))
        assert app.screen.query_one(OptionList).option_count == 2
        await pilot.press("down", "enter")
        await until(pilot, lambda: app.model == "gpt-b")
        assert ui.load_config()["model"] == "gpt-b"
        fake.limit = False
        await pilot.press("a", "enter")
        await until(pilot, lambda: fake.asked)
        assert fake.asked[0]["model"] == "gpt-b"




async def test_quit_from_login(fake):
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        await pilot.press("ctrl+q")
        await until(pilot, lambda: not app.is_running)


async def test_copy_link_and_code(fake):
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: isinstance(app.screen, ui.LoginScreen))
        await pick(app, pilot, "link")
        await until(pilot, lambda: fake.opened)
        await pick(app, pilot, "copy")
        assert fake.copied == fake.opened
        await pick(app, pilot, "back")
        await pick(app, pilot, "code")
        await until(pilot, lambda: app.screen.code)
        await pick(app, pilot, "copy-code")
        assert fake.copied[-1] == "ABCD-1234"


async def test_command_menu_and_copy_answer(fake):
    sign_in(fake)
    app = ui.LemonTrade(fake.session)
    async with app.run_test(size=(100, 40)) as pilot:
        await until(pilot, lambda: app.model)
        menu, prompt = app.query_one("#commands", OptionList), app.query_one(ui.Prompt)
        await pilot.press("/")
        await until(pilot, lambda: menu.display)
        assert menu.option_count == len(ui.COMMANDS)
        await pilot.press("down", "down", "down", "tab")
        assert prompt.text == "/copy"
        await pilot.press("escape")
        assert not menu.display
        prompt.clear()
        await pilot.press("a", "enter")
        await until(pilot, lambda: not app.busy and app.last_answer)
        await pilot.press("/", "c", "enter")
        await until(pilot, lambda: fake.copied)
        assert fake.copied == ["Xin **chào** bạn"] and prompt.text == "" and not menu.display


def test_clipboard_reports_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert clipboard.copy("x") is False
