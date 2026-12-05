import os
import shlex
import signal
import subprocess
import platform
from pathlib import Path

import mss
import mss.tools
import psutil
from fastmcp import FastMCP
from fastmcp.utilities.types import Image

try:
    from fastmcp.server.auth import StaticTokenVerifier
except ImportError:
    from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

AUTH_TOKEN = os.environ.get("MCP_AUTH_TOKEN")
if not AUTH_TOKEN:
    raise RuntimeError("Thiếu biến môi trường MCP_AUTH_TOKEN!")

# Bảo vệ toàn bộ MCP endpoint bằng Bearer Token
auth = StaticTokenVerifier(
    tokens={
        AUTH_TOKEN: {
            "client_id": "github-runner-admin",
            "scopes": ["admin"],
        }
    }
)

mcp = FastMCP("GitHub-Runner-MCP", auth=auth)


@mcp.tool()
def run_cli(command: str, cwd: str | None = None, timeout: int = 60) -> dict:
    """Thực thi lệnh shell (CLI) trên runner."""
    try:
        res = subprocess.run(
            command,
            shell=True,
            cwd=cwd or os.getcwd(),
            capture_output=True,
            text=True,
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
    """Thực thi lệnh với quyền Administrator (sudo root) trên Ubuntu runner."""
    sudo_cmd = f"sudo bash -c {shlex.quote(command)}"
    return run_cli(sudo_cmd, timeout=timeout)


@mcp.tool()
def capture_screen(monitor: int = 1) -> Image:
    """Chụp màn hình ảo (Xvfb DISPLAY) và trả về ảnh PNG cho AI Client."""
    with mss.mss() as sct:
        monitors = sct.monitors
        idx = monitor if 0 <= monitor < len(monitors) else 1
        sct_img = sct.grab(monitors[idx])
        png_bytes = mss.tools.to_png(sct_img.rgb, sct_img.size)
        return Image(data=png_bytes, format="png")


@mcp.tool()
def gui_action(action: str, x: int = 0, y: int = 0, text: str = "") -> str:
    """
    Điều khiển chuột/bàn phím trên màn hình ảo qua xdotool.
    action hỗ trợ: 'move', 'click', 'double_click', 'right_click', 'type', 'key'
    """
    display_env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":99")}
    cmd_map = {
        "move": ["xdotool", "mousemove", str(x), str(y)],
        "click": ["xdotool", "mousemove", str(x), str(y), "click", "1"],
        "double_click": ["xdotool", "mousemove", str(x), str(y), "click", "--repeat", "2", "1"],
        "right_click": ["xdotool", "mousemove", str(x), str(y), "click", "3"],
        "type": ["xdotool", "type", "--delay", "20", text],
        "key": ["xdotool", "key", text],
    }
    if action not in cmd_map:
        return f"Action không hợp lệ. Hỗ trợ: {list(cmd_map.keys())}"

    res = subprocess.run(cmd_map[action], env=display_env, capture_output=True, text=True)
    if res.returncode != 0:
        return f"Lỗi xdotool: {res.stderr}"
    return f"Đã thực hiện {action} thành công."


@mcp.tool()
def read_file(path: str, max_bytes: int = 100_000) -> str:
    """Đọc nội dung file trên hệ thống."""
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
    """Liệt kê thư mục và kích thước file."""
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
    """Lấy thông tin CPU, RAM, Disk, OS của runner."""
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "os": platform.platform(),
        "hostname": platform.node(),
        "user": os.environ.get("USER"),
        "cpu_count": psutil.cpu_count(),
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_used_percent": mem.percent,
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "display": os.environ.get("DISPLAY"),
    }


@mcp.tool()
def stop_session() -> str:
    """Tắt MCP Server và kết thúc workflow GitHub Actions ngay lập tức."""
    os.kill(os.getpid(), signal.SIGTERM)
    return "Đang tắt server..."


if __name__ == "__main__":
    port = int(os.environ.get("MCP_PORT", "8000"))
    mcp.run(transport="http", host="127.0.0.1", port=port)
