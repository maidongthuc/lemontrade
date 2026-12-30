"""Giao diện trong terminal: màn hình đăng nhập và màn hình chat. Chạy: lemontrade"""

import asyncio
import json
import subprocess
import sys

from textual import work
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Key
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.theme import Theme
from textual.widgets import Input, Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.worker import Worker

from lemontrade import clipboard, mcp
from lemontrade.agent import Conversation, list_models
from lemontrade.auth import CODE_PAGE, CONFIG_DIR, CodeLogin, CodexError, LinkLogin, Session, SignedOut

CONFIG_FILE = CONFIG_DIR / "config.json"
COMMANDS = {
    "/model": "Switch model",
    "/mcp": "Manage MCP servers and tools",
    "/new": "Start a new chat",
    "/copy": "Copy the last answer",
    "/logout": "Sign out of ChatGPT",
    "/help": "Show keys and commands",
    "/exit": "Quit",
}
HELP = "\n".join([
    "| Key | |", "|---|---|",
    "| `Enter` | Send |", "| `Ctrl+J` | New line |", "| `Esc` | Stop the answer |", "| `Ctrl+N` | New chat |",
    "| `Ctrl+C` | Copy the text selected with the mouse |", "| `Ctrl+Q` | Quit |",
    *(f"| `{name}` | {text} |" for name, text in COMMANDS.items()),
])  # fmt: skip
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
LEMON = Theme(
    name="lemon", dark=True, primary="#f2cc4d", secondary="#9ccc65", accent="#f2cc4d", warning="#f2a94d", error="#ef6b6b",
    success="#9ccc65", foreground="#e6e6e6", background="#141416", surface="#1b1b1f", panel="#26262b",
)  # fmt: skip


def load_config() -> dict:
    """model: đang dùng. allowed_tools: ["server/tool"] được chạy mà không cần hỏi."""
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(**changes) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({**load_config(), **changes}, indent=2), encoding="utf-8")


def choice(id: str, text: str, hint: str = "") -> Option:
    return Option(Content.assemble(text, (f"  {hint}", "dim")) if hint else Content(text), id=id)


class LoginScreen(Screen[bool]):
    """Trả về True khi đã đăng nhập."""

    BINDINGS = [("escape", "back", "Back")]
    START = [
        choice("link", "Sign in with your browser"),
        choice("code", "Sign in with a code", "when using SSH"),
        choice("quit", "Quit"),
    ]
    LINK = [
        choice("copy", "Copy link"),
        choice("open", "Open browser again"),
        choice("show", "Show full link", "to copy it by hand"),
        choice("back", "Back"),
    ]
    CODE = [
        choice("open", "Open the page in your browser"),
        choice("copy-code", "Copy code"),
        choice("copy", "Copy page link"),
        choice("back", "Back"),
    ]

    def __init__(self, session: Session, message: str = "") -> None:
        super().__init__()
        self.session, self.message = session, message
        self.link = self.code = ""
        self.login: LinkLogin | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="card"):
            yield Static("🍋 [b $primary]LemonTrade[/]")
            yield Static("Chat with your ChatGPT plan's Codex models", classes="muted")
            yield Static(self.message, id="info", markup=False)
            yield Static(id="target", markup=False)
            yield OptionList(id="actions")
            yield Input(placeholder="http://localhost:1455/auth/callback?code=...", id="address")
            yield Static("↑↓ choose   Enter select   Esc back   Ctrl+Q quit", classes="muted", id="keys")

    def on_mount(self) -> None:
        self.query_one("#address").border_title = "Browser on another computer? Paste the last page's address"
        self.show(self.START, self.message)

    def show(self, actions: list[Option], info: str = "", target: str = "") -> None:
        for name, text in (("#info", info), ("#target", target)):
            line = self.query_one(name, Static)
            line.update(text)
            line.display = bool(text)
        menu = self.query_one("#actions", OptionList)
        menu.clear_options().add_options(actions)
        menu.highlighted = 0
        menu.focus()
        address = self.query_one("#address", Input)
        address.display, address.value = actions is self.LINK, ""

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        match event.option_id:
            case "link":
                self.sign_in(with_code=False)
            case "code":
                self.sign_in(with_code=True)
            case "copy":
                self.app.copy_and_tell(self.link, "Link copied")
            case "copy-code":
                self.app.copy_and_tell(self.code, "Code copied")
            case "open":
                self.app.open_url(self.link)
            case "show":
                self.app.run_worker(self.app.print_link(self.link))  # của app: đăng nhập xong giữa chừng cũng không bị ngắt
            case "back":
                self.action_back()
            case "quit":
                self.app.exit()

    def action_back(self) -> None:
        self.workers.cancel_node(self)
        self.show(self.START)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self.login:
            try:
                self.login.receive(event.value)
            except CodexError as err:
                self.notify(str(err), severity="error", markup=False)

    @work(exclusive=True)
    async def sign_in(self, with_code: bool) -> None:
        login = None
        try:
            if with_code:
                login = await CodeLogin.start()
                self.link, self.code = CODE_PAGE, login.code
                self.show(self.CODE, f"Open {CODE_PAGE} and enter this code. Never share it.", login.code)
            else:
                login = self.login = LinkLogin()
                self.link = login.link
                if await login.listen():
                    self.show(self.LINK, "Finish signing in in your browser. This screen continues by itself.")
                else:
                    self.show(self.LINK, "Port 1455 is in use. After signing in, paste the address of the last page below.")
                self.app.open_url(login.link)
            await login.finish(self.session)
        except CodexError as err:
            self.show(self.START, str(err))
        else:
            self.dismiss(True)
        finally:
            if isinstance(login, LinkLogin):
                login.close()
                if self.login is login:
                    self.login = None


class ModelScreen(ModalScreen[str | None]):
    """Chọn model."""

    BINDINGS = [("escape", "dismiss(None)", "Close")]

    def __init__(self, names: list[str], current: str) -> None:
        super().__init__()
        self.names, self.current = names, current

    def compose(self) -> ComposeResult:
        menu = OptionList(*(choice(name, name, "current" if name == self.current else "") for name in self.names), id="models")
        menu.border_title, menu.border_subtitle = "Model", "Enter select   Esc close"
        yield menu

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = self.names.index(self.current) if self.current in self.names else 0

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_id)


class ApproveScreen(ModalScreen[str]):
    """Hỏi trước khi chạy một tool MCP. Trả về once, always hoặc deny."""

    BINDINGS = [("escape", "dismiss('deny')", "Deny")]

    def __init__(self, server: str, tool: str, args: dict) -> None:
        super().__init__()
        self.server, self.tool, self.args = server, tool, args

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog") as box:
            box.border_title = "Allow this tool call?"
            yield Static(f"{self.server} · {self.tool}", classes="name", markup=False)
            with VerticalScroll(id="args", can_focus=False):
                yield Static(json.dumps(self.args, indent=2, ensure_ascii=False) if self.args else "(no arguments)", markup=False)
            yield OptionList(choice("once", "Allow once"), choice("always", "Always allow this tool", "with any arguments"),
                             choice("deny", "Deny"))  # fmt: skip

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = 2  # đang gõ dở mà bấm Enter thì là từ chối, không phải đồng ý

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_id)


class McpScreen(ModalScreen[None]):
    """Danh sách server; chọn một server thì xem tool của nó."""

    BINDINGS = [("escape", "back", "Back")]

    def __init__(self) -> None:
        super().__init__()
        self.server = ""  # server đang xem, "" là danh sách
        self.sure = False  # đã bấm Remove một lần

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield OptionList()
            yield Input(placeholder="docs https://docs.langchain.com/mcp   or   files npx -y some-package /folder", id="add")

    def on_mount(self) -> None:
        self.query_one("#add").border_title = "Name, then a URL or a command"
        self.query_one("#add").display = False
        self.fill()

    def fill(self, top: bool = True) -> None:
        """top: đưa con trỏ về đầu. Khi chỉ cập nhật trạng thái thì giữ nguyên chỗ."""
        servers, menu, box = self.app.mcp.servers, self.query_one(OptionList), self.query_one(".dialog")
        self.server = self.server if self.server in servers else ""
        if self.server:
            server = servers[self.server]
            rows = [choice(f"tool:{n}", n, "always allowed" if f"{self.server}/{n}" in self.app.allowed else "asks first") for n in server.tools]
            if server.error:
                rows.append(Option(Content(server.error), disabled=True))
                if "command" in server.config:
                    rows.append(Option(Content(f"Log: {mcp.LOG_DIR / self.server}.log"), disabled=True))
            rows += [choice("remove", "Press Enter again to remove" if self.sure else "Remove server"), choice("back", "Back")]
        else:
            names = {"connecting": "connecting…", "error": "failed", "off": "disabled"}
            rows = [choice(f"server:{n}", n, names.get(s.status) or f"{len(s.tools)} tools") for n, s in servers.items()]
            rows += [choice("add", "Add server"), choice("reload", "Reconnect all", "after editing mcp.json"), choice("close", "Close")]
        box.border_title = f"MCP · {self.server}" if self.server else "MCP servers"
        box.border_subtitle = "Enter on a tool: ask first / always allow" if self.server else str(mcp.MCP_FILE)
        here = 0 if top else menu.highlighted or 0
        menu.clear_options().add_options(rows)
        menu.highlighted = min(here, len(rows) - 1)

    def action_back(self) -> None:
        if self.query_one("#add").display:
            self.query_one("#add").display = False
            self.query_one(OptionList).focus()
        elif self.server:
            self.server, self.sure = "", False
            self.fill()
        else:
            self.dismiss()

    async def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        kind, _, name = event.option_id.partition(":")
        try:
            if kind == "server":
                self.server, self.sure = name, False
                self.fill()
            elif kind == "tool":
                self.app.allow(f"{self.server}/{name}", f"{self.server}/{name}" not in self.app.allowed)
                self.fill(top=False)
            elif kind == "remove" and not self.sure:
                self.sure = True
                self.fill(top=False)
            elif kind == "remove":
                for tool in [t for t in self.app.allowed if t.startswith(f"{self.server}/")]:
                    self.app.allow(tool, False)
                await self.app.mcp.remove(self.server)
                self.fill()
            elif kind == "add":
                self.query_one("#add", Input).display = True
                self.query_one("#add", Input).focus()
            elif kind == "reload":
                await self.app.mcp.reload()
            else:  # back, close
                self.action_back()
        except (mcp.McpError, OSError) as err:
            self.notify(str(err), severity="error", markup=False)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        try:
            self.app.mcp.add(event.value)
        except (mcp.McpError, OSError) as err:
            self.notify(str(err), severity="error", markup=False)
            return
        event.input.value = ""
        self.action_back()


class Prompt(TextArea):
    """Ô nhập nhiều dòng: Enter gửi, Ctrl+J (hoặc Shift+Enter, tuỳ terminal) xuống dòng. Gõ "/" thì hiện các lệnh."""

    class Sent(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    @property
    def menu(self) -> OptionList:
        return self.screen.query_one("#commands", OptionList)

    def on_text_area_changed(self) -> None:
        found = [choice(n, f"{n:<8}", text) for n, text in COMMANDS.items() if self.text.startswith("/") and n.startswith(self.text.lower())]
        self.menu.clear_options().add_options(found)
        self.menu.display = bool(found)
        if found:
            self.menu.highlighted = 0

    async def _on_key(self, event: Key) -> None:
        key, menu = event.key, self.menu
        if menu.display and key in ("up", "down", "tab", "escape"):
            if key == "up":
                menu.action_cursor_up()
            elif key == "down":
                menu.action_cursor_down()
            elif key == "tab":
                self.text = menu.highlighted_option.id
                self.move_cursor(self.document.end)
            else:
                menu.display = False
        elif key == "enter":
            text = menu.highlighted_option.id if menu.display else self.text.strip()
            if text:
                self.post_message(self.Sent(text))
        elif key in ("ctrl+j", "shift+enter"):
            self.insert("\n")
        else:
            return  # TextArea tự xử lý
        event.stop()
        event.prevent_default()


class LemonTrade(App[None]):
    TITLE = "LemonTrade"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [("escape", "stop", "Stop"), ("ctrl+n", "new", "New chat"), Binding("ctrl+q", "quit", "Quit", priority=True)]
    CSS = """
    .muted { color: $text-muted; }
    OptionList { height: auto; border: none; padding: 0; background: transparent; scrollbar-size-vertical: 1; }
    OptionList:focus { border: none; }
    OptionList > .option-list--option { padding: 0 1; }
    OptionList > .option-list--option-highlighted, OptionList:focus > .option-list--option-highlighted {
        background: $primary 20%; color: $primary; text-style: bold; }

    LoginScreen { align: center middle; }
    #card { width: 72; max-width: 100%; height: auto; padding: 1 2; }
    #info { margin-top: 1; }
    #target { margin-top: 1; color: $primary; text-style: bold; }
    #actions { margin: 1 0; }
    #address { border: round $panel; height: 3; background: transparent; padding: 0 1; }
    #address:focus { border: round $primary; }

    ModelScreen { align: center middle; }
    #models { width: 50; max-width: 90%; max-height: 80%; border: round $primary; background: $surface; padding: 0 1; }

    ApproveScreen, McpScreen { align: center middle; }
    .dialog { width: 80; max-width: 95%; height: auto; max-height: 90%; border: round $primary; background: $surface; padding: 0 1; }
    .dialog OptionList { max-height: 20; }
    .dialog .name { color: $primary; text-style: bold; }
    #args { height: auto; max-height: 15; margin: 1 0; color: $text-muted; }
    #add { border: round $primary; height: 3; background: transparent; padding: 0 1; }

    #chat { height: 1fr; padding: 1 2 0 2; scrollbar-size-vertical: 1; }
    #chat > * { max-width: 110; }
    #chat Markdown { padding: 0; margin: 0; }
    .question { color: $primary; margin: 1 0; padding-left: 1; border-left: outer $primary; }
    .steps { color: $text-muted; padding-left: 2; margin-bottom: 1; }
    .error { color: $error; }
    #commands { max-height: 8; margin: 0 2; display: none; }
    Prompt { height: auto; min-height: 3; max-height: 10; margin: 0 1; padding: 0 1; border: round $panel; background: transparent; }
    Prompt:focus { border: round $primary; }
    Prompt .text-area--cursor-line { background: transparent; }
    #bar { height: 1; padding: 0 3; color: $text-muted; }
    #hint { width: 1fr; }
    #model { width: auto; }
    """

    def __init__(self, session: Session | None = None) -> None:
        super().__init__()
        self.session = session or Session()
        config = load_config()
        self.model = str(config.get("model") or "")
        self.allowed: set[str] = {str(name) for name in config.get("allowed_tools") or []}  # "server/tool"
        self.mcp = mcp.Mcp(self.approve, self.mcp_changed)
        self.asking = asyncio.Lock()  # nhiều tool cùng gọi thì hỏi từng cái
        self.conversation: Conversation | None = None
        self.job: Worker | None = None  # câu trả lời đang được viết
        self.last_answer = ""
        self.frame = 0

    def compose(self) -> ComposeResult:
        yield VerticalScroll(id="chat")
        yield OptionList(id="commands")
        yield Prompt(placeholder="Ask anything, or type / for commands", id="prompt", highlight_cursor_line=False)
        with Horizontal(id="bar"):
            yield Static(id="hint", markup=False)
            yield Static(id="model", markup=False)

    async def on_mount(self) -> None:
        self.register_theme(LEMON)
        self.theme = "lemon"
        main = self.screen_stack[0]
        main.query_one("#commands").can_focus = False
        main.query_one("#chat").can_focus = False  # chuột vẫn cuộn được, ô nhập luôn giữ con trỏ
        self.set_interval(0.1, self.spin)
        await self.action_new()
        try:
            await self.mcp.reload()
        except mcp.McpError as err:
            self.notify(str(err), severity="error", markup=False)
        if self.session.signed_in:
            self.prepare()
        else:
            self.ask_sign_in()

    async def on_unmount(self) -> None:
        await self.mcp.close()  # tắt các server chạy trên máy

    # ---------- MCP ----------
    def mcp_changed(self) -> None:
        if self.is_running and self.screen_stack:
            self.show_status()
            if isinstance(self.screen, McpScreen) and self.screen.is_mounted:
                self.screen.fill(top=False)

    def allow(self, tool: str, yes: bool) -> None:
        self.allowed = self.allowed | {tool} if yes else self.allowed - {tool}
        save_config(allowed_tools=sorted(self.allowed))

    async def approve(self, server: str, tool: str, args: dict) -> bool:
        async with self.asking:
            if f"{server}/{tool}" in self.allowed:
                return True
            answer: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
            self.push_screen(ApproveScreen(server, tool, args), lambda value: answer.done() or answer.set_result(value))
            decision = await answer
            if decision == "always":
                self.allow(f"{server}/{tool}", True)
            return decision in ("once", "always")

    # ---------- clipboard và trình duyệt ----------
    def copy_to_clipboard(self, text: str) -> bool:
        """Ctrl+C trên chữ đang bôi đen cũng đi qua đây. Vẫn gửi OSC 52: qua SSH thì chỉ còn cách đó."""
        super().copy_to_clipboard(text)
        return clipboard.copy(text)

    def copy_and_tell(self, text: str, done: str) -> None:
        if self.copy_to_clipboard(text):
            self.notify(done)
        else:
            self.notify("Asked the terminal to copy it. If pasting gives nothing, copy it by hand.", severity="warning")

    async def print_link(self, link: str) -> None:
        """Tạm rời giao diện, in link ra terminal thường để bôi đen hoặc Ctrl+bấm."""
        try:
            with self.suspend():
                print(f"\nOpen this link to sign in:\n\n{link}\n\nPress Enter to go back.", flush=True)
                await asyncio.to_thread(sys.stdin.readline)
        except SuspendNotSupported:
            self.notify("This terminal cannot show the link here.", severity="error")

    def open_url(self, url: str, *, new_tab: bool = True) -> None:
        """Mở trình duyệt mà chữ nó in ra không làm hỏng giao diện."""
        quiet = subprocess.DEVNULL
        subprocess.Popen([sys.executable, "-m", "webbrowser", url], stdin=quiet, stdout=quiet, stderr=quiet, start_new_session=True)

    # ---------- dòng trạng thái ----------
    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.is_finished

    def show_status(self) -> None:
        main = self.screen_stack[0]
        try:
            plan = self.session.account()[1] if self.session.signed_in else ""
        except CodexError:
            plan = ""
        ready = sum(server.status == "ready" for server in self.mcp.servers.values())
        servers = f"mcp {ready}/{len(self.mcp.servers)}" if self.mcp.servers else ""
        main.query_one("#model", Static).update(" · ".join(filter(None, [self.model or "no model", plan, servers])))
        hint = self.working() if self.busy else "Enter send   Ctrl+J new line   / commands"
        main.query_one("#hint", Static).update(hint)

    def working(self) -> str:
        return f"{SPINNER[self.frame]} {'Connecting MCP servers' if self.mcp.connecting else 'Answering'}   Esc stop"

    def spin(self) -> None:
        if self.busy:
            self.frame = (self.frame + 1) % len(SPINNER)
            self.screen_stack[0].query_one("#hint", Static).update(self.working())

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        if event.worker is self.job:
            self.show_status()

    # ---------- đăng nhập và model ----------
    def ask_sign_in(self, message: str = "") -> None:
        self.show_status()
        if not isinstance(self.screen, LoginScreen):
            self.push_screen(LoginScreen(self.session, message), lambda done: self.prepare() if done else None)

    def failed(self, err: CodexError) -> None:
        if isinstance(err, SignedOut):
            self.ask_sign_in(str(err))
        else:
            self.notify(str(err), severity="error", markup=False)

    @work(exclusive=True, group="models")
    async def prepare(self, choose: bool = False) -> None:
        """Lấy danh sách model. Chưa chọn model, hoặc gói không còn model đó, thì dùng model OpenAI đề nghị."""
        self.show_status()
        try:
            names = await list_models(self.session)
        except CodexError as err:
            self.failed(err)
            return
        if not names:
            self.notify("Your ChatGPT plan has no model that works here.", severity="error")
            return
        if choose:
            self.push_screen(ModelScreen(names, self.model), self.use_model)
        elif self.model not in names:
            self.use_model(names[0])

    def use_model(self, name: str | None) -> None:
        if name:
            self.model = name
            save_config(model=name)
            if self.conversation:
                self.conversation.use(name)
            self.show_status()

    # ---------- chat ----------
    async def action_new(self) -> None:
        self.action_stop()
        self.conversation, self.last_answer = None, ""
        main = self.screen_stack[0]
        chat = main.query_one("#chat")
        await chat.remove_children()
        await chat.mount(Static("🍋 [b $primary]LemonTrade[/]  [dim]What would you like to know?[/]"))
        main.query_one(Prompt).focus()

    def action_stop(self) -> None:
        if self.busy:
            self.job.cancel()

    async def on_prompt_sent(self, event: Prompt.Sent) -> None:
        text, prompt = event.text, self.query_one(Prompt)
        if text.startswith("/") and len(text.split()) == 1:
            prompt.clear()
            await self.command(text.lower())
        elif self.busy:
            self.notify("Wait for the answer, or press Esc to stop it.")
        elif not self.session.signed_in:
            self.ask_sign_in()
        elif not self.model:
            self.notify("Still loading models. Send again in a moment.")
            self.prepare()
        else:
            prompt.clear()
            self.conversation = self.conversation or Conversation(self.session, self.model, self.mcp)
            self.job = self.run_worker(self.answer(self.conversation, text), group="answer")
            self.show_status()

    async def command(self, name: str) -> None:
        match name:
            case "/new":
                await self.action_new()
            case "/model":
                self.prepare(choose=True)
            case "/mcp":
                self.push_screen(McpScreen())
            case "/copy":
                if self.last_answer:
                    self.copy_and_tell(self.last_answer, "Answer copied")
                else:
                    self.notify("There is no answer to copy yet.", severity="warning")
            case "/logout":
                await self.action_new()
                await self.session.sign_out()
                self.ask_sign_in("You are signed out.")
            case "/help":
                chat = self.query_one("#chat")
                await chat.mount(Markdown(HELP))
                chat.anchor()
            case "/exit" | "/quit":
                self.exit()
            case _:
                self.notify(f"Unknown command {name}. Type / to see all commands.", severity="warning", markup=False)

    async def answer(self, conversation: Conversation, text: str) -> None:
        chat = self.query_one("#chat")
        reply, steps = Markdown(), Static(classes="steps", markup=False)  # steps: model đã tìm gì trên web, gọi tool nào
        steps.display = False
        await chat.mount(Static(text, classes="question", markup=False), steps, reply)
        chat.anchor()  # cuộn theo chữ mới, trừ khi người dùng cuộn lên
        stream = Markdown.get_stream(reply)
        parts = conversation.ask(text)
        written, done, note = "", [], None
        try:
            async for kind, part in parts:
                if kind == "step":
                    done.append(part)
                    steps.update("\n".join(done))
                    steps.display = True
                else:
                    written += part
                    await stream.write(part)
        except asyncio.CancelledError:
            note = Static("Stopped", classes="note muted")
            raise
        except Exception as err:  # kể cả lỗi lạ của thư viện: báo ra chứ không làm sập app
            note = Static(str(err) or type(err).__name__, classes="error", markup=False)
            if isinstance(err, SignedOut):
                self.ask_sign_in(str(err))
        finally:
            await parts.aclose()  # nhớ phần đã viết trước khi nhận câu hỏi tiếp
            await stream.stop()
            if conversation is self.conversation:  # chưa bị /new xoá
                self.last_answer = written or self.last_answer
                if note and reply.is_attached:
                    chat.mount(note)


def main() -> None:
    LemonTrade().run()


if __name__ == "__main__":
    main()
