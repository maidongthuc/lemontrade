<div align="center">

# 🍋 LemonTrade

**Chat với model của ChatGPT / Codex ngay trong terminal.**<br>
Tìm web, gắn MCP, dùng luôn gói ChatGPT của bạn, không cần API key.

![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Textual](https://img.shields.io/badge/UI-Textual-f2cc4d)
![LangChain](https://img.shields.io/badge/Agent-LangChain-1C3C3C?logo=langchain&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-9ccc65)

<img src="docs/chat.png" alt="Màn hình chat của LemonTrade" width="820">

</div>

## ✨ Tính năng

| | |
|---|---|
| 🔑 **Đăng nhập bằng ChatGPT** | Qua trình duyệt, hoặc bằng mã khi dùng SSH |
| 🌐 **Tìm web** | Model tự tìm khi cần tin mới hay giá, có link nguồn |
| 🔌 **MCP** | Gắn server chạy trên máy hoặc qua URL, quản lý bằng `/mcp` |
| 🛡️ **Hỏi trước khi chạy tool** | Mỗi lần gọi tool MCP đều chờ bạn đồng ý |
| ⚡ **Gọn trong terminal** | Câu trả lời hiện dần, có bảng và code, gõ `/` để xem lệnh |

## 🚀 Cài đặt

Cần có: gói ChatGPT dùng được Codex. Chạy trên Linux; macOS chưa được thử; Windows nên dùng WSL.

**1. Cài [uv](https://docs.astral.sh/uv/)**, rồi mở terminal mới. Không cần cài Python trước, `uv` tự lo.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**2. Cài LemonTrade**

```bash
uv tool install git+https://github.com/maidongthuc/lemontrade.git
```

**3. Chạy**

```bash
lemontrade
```

| Việc | Lệnh |
|---|---|
| Cập nhật bản mới | `uv tool upgrade lemontrade` |
| Gỡ | `uv tool uninstall lemontrade` |
| Terminal không tìm thấy `lemontrade` | `uv tool update-shell`, rồi mở terminal mới |

## 🔑 Đăng nhập

<div align="center">
<img src="docs/login.png" alt="Màn hình đăng nhập" width="640">
</div>

- **Sign in with your browser**: trang của OpenAI tự mở, đăng nhập xong là app tự nhận. Trình duyệt không mở thì chọn
  `Copy link` hoặc `Show full link`.
- **Sign in with a code**: dùng khi chạy qua SSH. Có tài khoản phải bật "device code" trong ChatGPT > Settings > Security.

Phiên đăng nhập nằm ở `~/.config/lemontrade/auth.json`, tách khỏi Codex CLI. File này không được mã hoá: **đừng gửi cho ai**.
Gõ `/logout` để xoá.

## ⌨️ Cách dùng

| Phím | Tác dụng | | Lệnh | Tác dụng |
|---|---|---|---|---|
| `Enter` | Gửi | | `/model` | Đổi model |
| `Ctrl+J` | Xuống dòng | | `/mcp` | Quản lý server MCP |
| `Esc` | Dừng câu trả lời | | `/new` | Chat mới |
| `Ctrl+N` | Chat mới | | `/copy` | Chép câu trả lời cuối |
| `Ctrl+C` | Chép chữ đang bôi đen | | `/logout` | Đăng xuất |
| `Ctrl+Q` | Thoát | | `/help`, `/exit` | Trợ giúp, thoát |

Cuộc chat chỉ được nhớ trong lúc app đang mở.

## 🔌 Gắn MCP

Gõ `/mcp`, chọn **Add server**, rồi nhập tên kèm URL hoặc lệnh:

```text
docs https://docs.langchain.com/mcp
files npx -y @modelcontextprotocol/server-filesystem /home/me/notes
```

<details>
<summary><b>Server cần API key</b></summary>

<br>

Sửa `~/.config/lemontrade/mcp.json` (cùng dạng `mcpServers` với Claude Code và Cursor), rồi chọn `/mcp` > **Reconnect all**:

```json
{
  "mcpServers": {
    "qua-url": {
      "type": "http",
      "url": "https://example.com/mcp",
      "headers": {"Authorization": "Bearer ${MY_API_KEY}"}
    },
    "chay-tren-may": {
      "command": "uvx",
      "args": ["some-server"],
      "env": {"API_KEY": "${MY_API_KEY}"}
    }
  }
}
```

`${MY_API_KEY}` lấy từ biến môi trường, ví dụ dòng `export MY_API_KEY="..."` trong `~/.bashrc`. Thêm `"disabled": true` để tạm
tắt một server.

</details>

<div align="center">
<img src="docs/approve.png" alt="Hỏi trước khi chạy tool" width="640">
</div>

> [!WARNING]
> - Đừng chọn **Always allow** cho tool đặt lệnh hay chuyển tiền.
> - Server chạy bằng lệnh có mọi quyền của bạn trên máy: chỉ thêm server bạn tin.
> - Bấm `Esc` khi tool đang chạy thì việc đó có thể đã xảy ra rồi.

Server lỗi thì chọn tên nó trong `/mcp` để xem lý do; log nằm ở `~/.config/lemontrade/mcp-logs/`. Chưa hỗ trợ server bắt đăng
nhập bằng trình duyệt (OAuth).

## 🛠️ Phát triển

```bash
git clone https://github.com/maidongthuc/lemontrade.git
cd lemontrade
uv tool install --editable .    # sửa code là có hiệu lực ở lần chạy sau
uv run pytest                   # dùng máy chủ OpenAI giả, không cần tài khoản
```

| File trong `src/lemontrade/` | Nội dung |
|---|---|
| `app.py` | Giao diện (Textual) |
| `agent.py` | Model, prompt, tìm web, `TOOLS` |
| `auth.py` | Đăng nhập, gia hạn, lưu phiên |
| `mcp.py` | Kết nối server MCP |
| `clipboard.py` | Chép vào clipboard |

## ⚠️ Lưu ý

- LemonTrade không phải sản phẩm của OpenAI. Cách đăng nhập này không được OpenAI hỗ trợ chính thức cho app khác, nên có thể
  ngừng chạy bất cứ lúc nào. Chat tính vào giới hạn Codex của gói ChatGPT.
- Câu trả lời và giá tìm trên web có thể sai hoặc trễ. Đây không phải lời khuyên đầu tư: hãy kiểm tra ở nguồn trước khi giao dịch.
