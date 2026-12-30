"""Chép chữ vào clipboard bằng công cụ của hệ điều hành.

Cách có sẵn của Textual (OSC 52) nhờ terminal chép hộ, nhưng terminal của GNOME (Ptyxis, GNOME Terminal) bỏ qua mà không báo.
"""

import os
import shutil
import subprocess


def _commands() -> list[list[str]]:
    found = []
    if os.environ.get("WAYLAND_DISPLAY"):
        found.append(["wl-copy"])
    if os.environ.get("DISPLAY"):
        found += [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
    return [*found, ["pbcopy"], ["clip.exe"]]  # macOS, WSL


def copy(text: str) -> bool:
    """True khi chắc chắn đã chép."""
    for command in _commands():
        if shutil.which(command[0]):
            try:
                quiet = subprocess.DEVNULL
                subprocess.run(command, input=text.encode(), stdout=quiet, stderr=quiet, timeout=3, check=True)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False
