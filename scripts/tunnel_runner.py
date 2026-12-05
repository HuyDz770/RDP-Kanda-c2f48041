import os
import re
import subprocess
import sys
import time
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def ensure_ssh_key() -> Path:
    ssh_dir = Path.home() / ".ssh"
    ssh_dir.mkdir(parents=True, exist_ok=True)
    key_path = ssh_dir / "id_ed25519"
    if not key_path.exists():
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return key_path


def wait_for_url(proc: subprocess.Popen, pattern: str, timeout: int = 25, reject_429: bool = False):
    regex = re.compile(pattern)
    start = time.time()
    lines = []
    # Đọc từng dòng từ stdout của tunnel
    while time.time() - start < timeout:
        if proc.poll() is not None:
            break
        line = proc.stdout.readline()
        if not line:
            time.sleep(0.2)
            continue
        clean = ANSI_RE.sub("", line).strip()
        if clean:
            lines.append(clean)
            print(f"[tunnel] {clean}", flush=True)
        if reject_429 and "429" in clean:
            return None, lines
        m = regex.search(clean)
        if m:
            url = m.group(0)
            if "localhost.run/docs" in url or "admin.localhost.run" in url:
                continue
            return url, lines
    return None, lines


def start_cf_named(cf_exe: str, token: str, url: str):
    if not token or not url:
        return None, None
    print("Đang khởi chạy Cloudflare Named Tunnel...", flush=True)
    proc = subprocess.Popen(
        [cf_exe, "tunnel", "--no-autoupdate", "run", "--token", token],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    time.sleep(5)
    if proc.poll() is None:
        return proc, url.rstrip("/")
    proc.terminate()
    return None, None


def start_cf_quick(cf_exe: str, port: int):
    print("Đang thử Cloudflare Quick Tunnel...", flush=True)
    proc = subprocess.Popen(
        [cf_exe, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    url, _ = wait_for_url(
        proc,
        r"https://[a-zA-Z0-9-]+\.trycloudflare\.com",
        timeout=20,
        reject_429=True,
    )
    if url:
        return proc, url
    proc.terminate()
    return None, None


def start_pinggy(port: int):
    print("Đang khởi chạy Pinggy SSH Tunnel...", flush=True)
    key = ensure_ssh_key()
    proc = subprocess.Popen(
        [
            "ssh.exe",
            "-p", "443",
            "-T",
            "-i", str(key),
            "-o", "StrictHostKeyChecking=no",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=30",
            "-R", f"0:127.0.0.1:{port}",
            "free.pinggy.io",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    url, _ = wait_for_url(proc, r"https://[a-zA-Z0-9.-]+\.pinggy\.link", timeout=25)
    if url:
        return proc, url
    proc.terminate()
    return None, None


def start_localhost_run(port: int):
    print("Đang khởi chạy localhost.run SSH Tunnel...", flush=True)
    key = ensure_ssh_key()
    proc = subprocess.Popen(
        [
            "ssh.exe",
            "-T",
            "-i", str(key),
            "-o", "StrictHostKeyChecking=no",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=30",
            "-R", f"80:127.0.0.1:{port}",
            "nokey@localhost.run",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    url, _ = wait_for_url(
        proc,
        r"https://[a-zA-Z0-9-]+\.(lhr\.life|lhrtunnel\.link|localhost\.run)",
        timeout=25,
    )
    if url:
        return proc, url
    proc.terminate()
    return None, None


def main():
    port = int(os.environ.get("MCP_PORT", "8000"))
    provider = os.environ.get("TUNNEL_PROVIDER", "auto")
    duration_min = int(os.environ.get("DURATION_MIN", "60"))
    cf_exe = os.environ.get("CF_EXE", "cloudflared.exe")
    cf_token = os.environ.get("CF_TUNNEL_TOKEN", "")
    cf_url = os.environ.get("CF_TUNNEL_URL", "")

    # 1. Khởi chạy MCP Server
    mcp_proc = subprocess.Popen([sys.executable, "scripts/mcp_server.py"])
    time.sleep(3)
    if mcp_proc.poll() is not None:
        print("Lỗi: MCP Server không thể khởi động!", file=sys.stderr)
        sys.exit(1)

    # 2. Khởi chạy Tunnel theo provider
    tunnel_proc, tunnel_url = None, None
    attempts = {
        "cloudflare_named": [lambda: start_cf_named(cf_exe, cf_token, cf_url)],
        "cloudflare_quick": [lambda: start_cf_quick(cf_exe, port)],
        "pinggy": [lambda: start_pinggy(port)],
        "localhost_run": [lambda: start_localhost_run(port)],
        "auto": (
            [lambda: start_cf_named(cf_exe, cf_token, cf_url)]
            if (cf_token and cf_url)
            else [
                lambda: start_cf_quick(cf_exe, port),
                lambda: start_pinggy(port),
                lambda: start_localhost_run(port),
            ]
        ),
    }

    for fn in attempts.get(provider, []):
        tunnel_proc, tunnel_url = fn()
        if tunnel_url:
            break

    if not tunnel_url:
        mcp_proc.terminate()
        print("Lỗi: Không khởi tạo được Tunnel nào!", file=sys.stderr)
        sys.exit(1)

    endpoint = f"{tunnel_url}/mcp"
    print("==========================================", flush=True)
    print(f"MCP Endpoint: {endpoint}", flush=True)
    print("==========================================", flush=True)

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write("## Windows Temporary MCP Server đã sẵn sàng\n")
            f.write(f"- **MCP Endpoint:** `{endpoint}`\n")
            f.write("- **Authorization Header:** `Bearer <MCP_AUTH_TOKEN>`\n")
            f.write(f"- **Provider:** `{provider}`\n")
            f.write(f"- **Thời gian tối đa:** `{duration_min}` phút\n")

    # 3. Giữ tiến trình chạy đến khi hết giờ hoặc MCP Server bị tắt bằng stop_session
    end_time = time.time() + duration_min * 60
    try:
        while time.time() < end_time and mcp_proc.poll() is None:
            time.sleep(5)
    finally:
        if tunnel_proc and tunnel_proc.poll() is None:
            tunnel_proc.terminate()
        if mcp_proc.poll() is None:
            mcp_proc.terminate()


if __name__ == "__main__":
    main()
