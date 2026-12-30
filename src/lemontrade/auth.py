"""Đăng nhập tài khoản ChatGPT như Codex, và giữ phiên đăng nhập trong một file.

Đây là đường Codex CLI dùng, KHÔNG phải API chính thức cho ứng dụng khác: OpenAI có thể đổi hoặc chặn bất cứ lúc nào.
Cách làm giống nexusai/src/nexusai/codex.py, nhưng chỉ có một người dùng nên không cần Postgres.
File đăng nhập (chỉ chủ máy đọc được): ~/.config/lemontrade/auth.json. Không đụng tới ~/.codex, vì mỗi mã gia hạn chỉ dùng
được một lần: dùng chung thì Codex CLI bị đăng xuất.
"""

import asyncio
import os
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from langchain_openai import chatgpt_oauth as oauth
from langchain_openai.chat_models import codex as library

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "lemontrade"
AUTH_FILE = CONFIG_DIR / "auth.json"

AUTH = "https://auth.openai.com"
CODE_URL, POLL_URL = f"{AUTH}/api/accounts/deviceauth/usercode", f"{AUTH}/api/accounts/deviceauth/token"
CODE_PAGE = f"{AUTH}/codex/device"
CODE_REDIRECT, LINK_REDIRECT = f"{AUTH}/deviceauth/callback", "http://localhost:1455/auth/callback"
TOKEN_URL, REVOKE_URL = f"{AUTH}/oauth/token", f"{AUTH}/api/accounts/oauth/revoke"
LINK_PORT = 1455  # OpenAI chỉ chấp nhận đúng cổng này
LOGIN_SECONDS = 15 * 60


class CodexError(Exception):
    """Lỗi hiện được cho người dùng."""


class SignedOut(CodexError):
    """Chưa đăng nhập, hoặc phiên không còn dùng được."""


def reason(response: httpx.Response) -> tuple[str, str]:
    """Mã lỗi và lời báo lỗi của OpenAI."""
    fallback = f"OpenAI answered with status {response.status_code}."
    try:
        body = response.json()
        error = body.get("error") or {}
    except (ValueError, AttributeError):
        return "", fallback
    if isinstance(error, str):
        return error, body.get("error_description") or error
    return str(error.get("code") or ""), str(error.get("message") or fallback)


async def _post(url: str, data: dict, form: bool = False) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            return await client.post(url, **({"data": data} if form else {"json": data}))
    except httpx.HTTPError as err:
        raise CodexError("Could not reach OpenAI. Check your internet connection.") from err


def _read_token(data: dict, old: oauth._ChatGPTToken | None = None) -> oauth._ChatGPTToken:
    """Câu trả lời của OpenAI -> token. Khi gia hạn, phần nào không gửi lại thì giữ như cũ."""
    if not data.get("access_token") or not (data.get("refresh_token") or old):
        raise CodexError("OpenAI did not finish the sign-in. Try again.")
    seconds = data.get("expires_in") or oauth.decode_jwt_claims(data["access_token"]).get("exp", time.time() + 3600) - time.time()
    id_token = data.get("id_token") or (old and old.id_token)
    info = oauth._extract_chatgpt_claims(id_token)
    return oauth._ChatGPTToken(
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token") or old.refresh_token,
        expires_at=oauth.datetime.now(oauth.UTC) + oauth.timedelta(seconds=int(seconds)),
        account_id=info["account_id"] or (old and old.account_id),
        plan_type=info["plan_type"] or (old and old.plan_type),
        user_id=info["user_id"] or (old and old.user_id),
        id_token=id_token,
    )


class Session(oauth._FileChatGPTOAuthTokenProvider):
    """Phiên đăng nhập trong file, tự gia hạn. Khoá file để hai cửa sổ lemontrade không gia hạn cùng lúc."""

    def __init__(self, path: Path = AUTH_FILE) -> None:
        super().__init__(path=path)

    @property
    def signed_in(self) -> bool:
        return self.path.exists()

    def account(self) -> tuple[str, str]:
        """Email và gói ChatGPT."""
        token = self._load_existing()
        return str(oauth.decode_jwt_claims(token.id_token or "").get("email") or ""), token.plan_type or ""

    def _read_from_disk(self) -> oauth._ChatGPTToken | None:
        try:
            return super()._read_from_disk()
        except RuntimeError as err:
            raise SignedOut("The saved sign-in cannot be read. Sign in again.") from err

    def _load_existing(self) -> oauth._ChatGPTToken:
        try:
            return super()._load_existing()
        except FileNotFoundError as err:
            raise SignedOut("You are not signed in to ChatGPT.") from err

    def _refresh_sync(self, existing: oauth._ChatGPTToken) -> oauth._ChatGPTToken:
        try:
            answer = httpx.post(TOKEN_URL, json=self._build_refresh_payload(existing.refresh_token), timeout=self.timeout)
        except httpx.HTTPError as err:
            raise CodexError("Could not reach OpenAI. Check your internet connection.") from err
        if answer.status_code in (400, 401):  # bị thu hồi, hoặc quá lâu không dùng
            self._forget()
            raise SignedOut("Your ChatGPT sign-in has expired. Sign in again.")
        if answer.status_code != 200:
            raise CodexError(f"Could not renew the sign-in: {reason(answer)[1]}")
        token = _read_token(answer.json(), existing)
        self._write_to_disk(token)
        self._cached = token
        return token

    async def renew(self, refused: str) -> None:
        """OpenAI vừa từ chối access token `refused`, dù chưa hết hạn."""

        def work() -> None:
            with self._lock, oauth._file_lock(self.path):
                self._cached = self._read_from_disk()  # cửa sổ khác có thể đã gia hạn rồi
                existing = self._load_existing()
                if existing.access_token == refused:
                    self._refresh_sync(existing)

        await asyncio.to_thread(work)

    def _forget(self) -> None:
        self._cached = None
        self.path.unlink(missing_ok=True)

    async def sign_out(self) -> None:
        """Xoá phiên ở máy này và báo OpenAI huỷ nó."""
        with self._lock, oauth._file_lock(self.path):
            try:
                token = self._read_from_disk()
            except SignedOut:
                token = None
            self._forget()
        if token:
            try:
                await _post(REVOKE_URL, {"token": token.refresh_token, "token_type_hint": "refresh_token",
                                         "client_id": oauth.CHATGPT_CLIENT_ID}, form=True)  # fmt: skip
            except CodexError:  # đã xoá ở đây rồi, phần này chỉ thêm an toàn
                pass

    async def exchange(self, code: str, verifier: str, redirect: str) -> None:
        """Đổi mã vừa nhận lấy token rồi lưu."""
        answer = await _post(TOKEN_URL, {"grant_type": "authorization_code", "client_id": oauth.CHATGPT_CLIENT_ID,
                                         "code": code, "code_verifier": verifier, "redirect_uri": redirect}, form=True)  # fmt: skip
        if answer.status_code != 200:
            raise CodexError("OpenAI did not accept this sign-in. Start again.")
        await asyncio.to_thread(self.save, _read_token(answer.json()))


class LinkLogin:
    """Đăng nhập trên trình duyệt. Xong thì OpenAI đưa trình duyệt về localhost:1455, app nghe ở đó.

    Trình duyệt ở máy khác (SSH) thì trang đó không mở được: người dùng dán địa chỉ của nó vào app, xem `receive`.
    """

    def __init__(self) -> None:
        self.verifier, challenge = oauth._generate_pkce_pair()
        self.state = secrets.token_urlsafe(24)
        self.link = oauth._build_authorize_url(
            client_id=oauth.CHATGPT_CLIENT_ID, redirect_uri=LINK_REDIRECT, state=self.state, code_challenge=challenge,
            extra_params={"id_token_add_organizations": "true", "codex_cli_simplified_flow": "true",
                          "originator": library.ORIGINATOR_VALUE},
        )  # fmt: skip
        self._code: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._door: asyncio.Server | None = None

    async def listen(self) -> bool:
        """False: cổng đang bận, người dùng phải dán địa chỉ."""
        try:
            self._door = await asyncio.start_server(self._at_door, "localhost", LINK_PORT, limit=16_384)
        except OSError:
            return False
        return True

    def close(self) -> None:
        if self._door:
            self._door.close()
            self._door = None

    def receive(self, address: str) -> None:
        """address: http://localhost:1455/auth/callback?code=...&state=..."""
        values = parse_qs(address.strip().partition("?")[2])
        state = values.get("state", [""])[0]
        if not state:
            raise CodexError("Paste the whole address. It starts with http://localhost:1455/auth/callback?code=")
        if not secrets.compare_digest(state.encode(), self.state.encode()):
            raise CodexError("This address is from another sign-in. Use the newest link.")
        if values.get("error"):
            raise CodexError(f"OpenAI: {(values.get('error_description') or values['error'])[0][:300]}")
        if not (code := values.get("code", [""])[0]):
            raise CodexError("This address has no code= part. Paste the whole address.")
        if not self._code.done():
            self._code.set_result(code)

    async def finish(self, session: Session) -> None:
        try:
            code = await asyncio.wait_for(self._code, LOGIN_SECONDS)
        except TimeoutError:
            raise CodexError("The sign-in has expired. Start again.") from None
        await session.exchange(code, self.verifier, LINK_REDIRECT)

    async def _at_door(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(10):
                line = (await reader.readuntil(b"\r\n")).decode("latin-1").split(" ")
                while await reader.readuntil(b"\r\n") != b"\r\n":
                    pass
                address = line[1] if len(line) == 3 else ""
                status, text = "404 Not Found", "Page not found."
                if urlsplit(address).path == "/auth/callback":
                    try:
                        self.receive(address)
                        status, text = "200 OK", "Sign-in received. Close this tab and go back to your terminal."
                    except CodexError as err:
                        status, text = "400 Bad Request", str(err)
                body = text.encode()
                writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\n"
                             f"X-Content-Type-Options: nosniff\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                             .encode() + body)  # fmt: skip
                await writer.drain()
        except (TimeoutError, OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()


class CodeLogin:
    """Đăng nhập bằng mã: mở trang của OpenAI trên máy nào cũng được, rồi nhập mã.

    Có tài khoản phải bật "device code" trong ChatGPT > Settings > Security.
    """

    def __init__(self, code: str, device: str, seconds: float) -> None:
        self.code, self._device, self._seconds = code, device, seconds

    @classmethod
    async def start(cls) -> "CodeLogin":
        answer = await _post(CODE_URL, {"client_id": oauth.CHATGPT_CLIENT_ID})
        if answer.status_code != 200:
            raise CodexError(f"OpenAI did not give a code. {reason(answer)[1]}")
        try:
            data = answer.json()
            return cls(data["user_code"], data["device_auth_id"], min(max(float(data.get("interval") or 5), 1), 30))
        except (ValueError, KeyError, TypeError) as err:
            raise CodexError("OpenAI sent an answer this app cannot read.") from err

    async def finish(self, session: Session) -> None:
        ends = time.monotonic() + LOGIN_SECONDS
        while time.monotonic() < ends:
            await asyncio.sleep(self._seconds)
            try:
                answer = await _post(POLL_URL, {"device_auth_id": self._device, "user_code": self.code})
            except CodexError:  # mất mạng chốc lát
                continue
            if answer.status_code == 200:
                try:
                    data = answer.json()
                    code, verifier = data["authorization_code"], data["code_verifier"]
                except (ValueError, KeyError, TypeError) as err:
                    raise CodexError("OpenAI sent an answer this app cannot read.") from err
                await session.exchange(code, verifier, CODE_REDIRECT)
                return
            kind, text = reason(answer)
            if "slow_down" in kind or answer.status_code == 429:
                self._seconds += 5
            elif answer.status_code < 500 and "pending" not in kind:
                raise CodexError("The code has expired. Start again." if answer.status_code == 404 else text)
        raise CodexError("The code has expired. Start again.")
