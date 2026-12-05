import ctypes
import io
import os
import platform
import signal
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import mss
import mss.tools
import psutil
import pyautogui
from PIL import ImageGrab
from fastmcp import FastMCP
from fastmcp.utilities.types import Image

try:
    from fastmcp.server.auth import StaticTokenVerifier
except ImportError:
    from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

pyautogui.FAILSAFE = False

AUTH_TOKEN = os.environ.get("MCP_AUTH_TOKEN")
if not AUTH_TOKEN:
    raise RuntimeError("Thiếu biến môi trường MCP_AUTH_TOKEN!")

auth = StaticTokenVerifier(
    tokens={
        AUTH_TOKEN: {
            "client_id": "github-win-runner-admin",
            "scopes": ["admin"],
        }
    }
)

mcp = FastMCP("GitHub-Windows-Runner-MCP", auth=auth)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


@mcp.tool()
def run_cli(
    command: str,
    shell: str = "powershell",
    cwd: str | None = None,
    timeout: int = 60,
) -> dict:
    """
    Thực thi lệnh CLI trên Windows runner.
    shell: 'powershell' (mặc định) hoặc 'cmd'.
    """
    try:
        if shell.lower() == "cmd":
            args = ["cmd.exe", "/c", command]
        else:
            args = [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ]

        res = subprocess.run(
            args,
            cwd=cwd or os.getcwd(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
        }
    except subprocess.TimeoutExpired:
        return {"returncode": -1, "stdout": "", "stderr": f"Quá thời gian ({timeout}s)"}


@mcp.tool()
def run_admin(command: str, timeout: int = 60) -> dict:
    """
    Thực thi lệnh PowerShell với quyền Administrator trên Windows runner.
    (Mặc định runneradmin trên GitHub Actions đã có quyền Administrator).
    """
    result = run_cli(command, shell="powershell", timeout=timeout)
    result["is_admin"] = is_admin()
    return result


@mcp.tool()
def capture_screen(monitor: int = 1) -> Image:
    """Chụp màn hình Windows Desktop và trả về ảnh PNG."""
    try:
        with mss.mss() as sct:
            monitors = sct.monitors
            idx = monitor if 0 <= monitor < len(monitors) else 1
            sct_img = sct.grab(monitors[idx])
            png_bytes = mss.tools.to_png(sct_img.rgb, sct_img.size)
            return Image(data=png_bytes, format="png")
    except Exception:
        img = ImageGrab.grab(all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Image(data=buf.getvalue(), format="png")


@mcp.tool()
def gui_action(
    action: str,
    x: int = 0,
    y: int = 0,
    text: str = "",
    keys: list[str] | None = None,
) -> str:
    """
    Điều khiển chuột/bàn phím trên Windows Desktop bằng PyAutoGUI.
    action hỗ trợ: 'screen_size', 'move', 'click', 'double_click', 'right_click', 'type', 'press', 'hotkey', 'scroll'
    - hotkey dùng keys, vd: ["ctrl", "c"] hoặc ["win", "r"]
    - scroll dùng x làm số nấc cuộn (dương lên, âm xuống)
    """
    if action == "screen_size":
        w, h = pyautogui.size()
        return f"{w}x{h}"
    if action == "move":
        pyautogui.moveTo(x, y)
    elif action == "click":
        pyautogui.click(x, y)
    elif action == "double_click":
        pyautogui.doubleClick(x, y)
    elif action == "right_click":
        pyautogui.rightClick(x, y)
    elif action == "type":
        pyautogui.write(text, interval=0.02)
    elif action == "press":
        pyautogui.press(text)
    elif action == "hotkey":
        if not keys:
            return "Cần truyền tham số keys (vd: ['win', 'r'])"
        pyautogui.hotkey(*keys)
    elif action == "scroll":
        pyautogui.scroll(x)
    else:
        return f"Action không hợp lệ: {action}"

    return f"Đã thực hiện '{action}' thành công."


@mcp.tool()
def read_file(path: str, max_bytes: int = 100_000) -> str:
    """Đọc nội dung file trên Windows."""
    p = Path(path).expanduser()
    if not p.exists():
        return f"Không tìm thấy file: {path}"
    data = p.read_bytes()[:max_bytes]
    return data.decode("utf-8", errors="replace")


@mcp.tool()
def write_file(path: str, content: str, append: bool = False) -> str:
    """Ghi hoặc nối thêm nội dung vào file."""
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with open(p, mode, encoding="utf-8") as f:
        f.write(content)
    return f"Đã ghi thành công vào {p}"


@mcp.tool()
def list_directory(path: str = ".") -> list[dict]:
    """Liệt kê file/thư mục."""
    p = Path(path).expanduser()
    if not p.is_dir():
        return [{"error": f"Không phải thư mục: {path}"}]
    items = []
    for entry in sorted(p.iterdir()):
        items.append({
            "name": entry.name,
            "is_dir": entry.is_dir(),
            "size": entry.stat().st_size if entry.is_file() else None,
        })
    return items


@mcp.tool()
def system_info() -> dict:
    """Lấy thông tin CPU, RAM, Disk, OS và quyền Admin của Windows runner."""
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    w, h = pyautogui.size()
    return {
        "os": platform.platform(),
        "hostname": platform.node(),
        "user": os.environ.get("USERNAME"),
        "is_admin": is_admin(),
        "screen_resolution": f"{w}x{h}",
        "cpu_count": psutil.cpu_count(),
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_used_percent": mem.percent,
        "disk_c_free_gb": round(disk.free / (1024**3), 2),
    }


@mcp.tool()
def stop_session() -> str:
    """Tắt MCP Server và kết thúc workflow ngay lập tức."""
    os.kill(os.getpid(), signal.SIGTERM)
    return "Đang tắt server..."


if __name__ == "__main__":
    port = int(os.environ.get("MCP_PORT", "8000"))
    mcp.run(transport="http", host="127.0.0.1", port=port)
