"""Install the admin as a socket-activated macOS service, preserving its environment."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import time
import urllib.request


def ensure_idle(port):
    def read(route):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/catalog/{route}", timeout=5) as response:
            return json.loads(response.read(16 * 1024 * 1024))

    for route in ("update", "browser", "link-check"):
        if read(route).get("state") not in ("idle", "completed", "stopped", "failed"):
            raise RuntimeError(f"{route} 任务仍在运行，未替换启动配置；请等待任务结束后重试。")
    transfer = read("transfer/status")
    if transfer["share"].get("state") not in ("idle", "completed", "stopped", "failed"):
        raise RuntimeError("分享服务仍在运行，未替换启动配置。")
    if transfer["importing"].get("state") not in ("idle", "ready", "completed", "stopped", "failed"):
        raise RuntimeError("导入任务仍在运行，未替换启动配置。")
    state = read("maintenance/status")
    if any(state.get(key) for key in ("busy", "changing", "scanning")):
        raise RuntimeError("扫描或维护任务仍在运行，未替换启动配置。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle-ms", type=int, default=1200000)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("此安装器仅用于 macOS launchd。其他平台可直接运行管理服务。")
    if args.idle_ms < 1000:
        parser.error("idle-ms 至少为 1000")
    app = Path(__file__).resolve().parents[1]
    project = app.parents[1]
    deployment = app / "deployment"
    node = shutil.which("node")
    if not node:
        raise RuntimeError("缺少 Node.js；管理服务需要 Node.js 24.12+。")
    label = "com.zq.douyin-library"
    service = f"gui/{os.getuid()}/{label}"
    agent = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    previous = agent.read_bytes() if agent.exists() else None
    config = plistlib.loads(previous) if previous else {}
    if config.get("Label", label) != label:
        raise RuntimeError("启动配置标签不同，未覆盖。")
    env = dict(config.get("EnvironmentVariables", {}))
    port = int(env.get("PORT", "3001"))
    if not 1 <= port <= 65535:
        raise RuntimeError("启动配置端口无效。")
    present = subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0
    if present:
        ensure_idle(port)
    wrapper = deployment / "launchd-socket"
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", '-DLISTEN_FD_ENV="LIBRARY_LISTEN_FD"',
                    str(app.parent / "viewer/deployment/launchd-socket.c"), "-o", str(wrapper)], check=True)
    env.setdefault("PATH", os.environ.get("PATH", "/usr/bin:/bin"))
    python = project / ".venv/bin/python"
    if python.exists():
        env.setdefault("PYTHON_EXECUTABLE", str(python))
    env.update({"PORT": str(port), "IDLE_MS": str(args.idle_ms)})
    config.pop("KeepAlive", None)
    config.pop("RunAtLoad", None)
    config.update({
        "Label": label,
        "ProgramArguments": [str(wrapper), node, str(app / "index.ts")],
        "WorkingDirectory": str(project),
        "ProcessType": "Background",
        "EnvironmentVariables": env,
        "Sockets": {"Listener": {"SockFamily": "IPv4", "SockNodeName": "127.0.0.1", "SockServiceName": str(port)}},
        "StandardOutPath": str(project / "logs/library-server.launchd.log"),
        "StandardErrorPath": str(project / "logs/library-server.launchd-error.log"),
    })
    (project / "logs").mkdir(exist_ok=True)
    if present:
        ensure_idle(port)
        subprocess.run(["launchctl", "bootout", service], check=True)
        for _ in range(50):
            if subprocess.run(["launchctl", "print", service], capture_output=True).returncode != 0:
                break
            time.sleep(0.1)
    try:
        agent.parent.mkdir(parents=True, exist_ok=True)
        agent.write_bytes(plistlib.dumps(config))
        agent.chmod(0o600)
        subprocess.run(["plutil", "-lint", str(agent)], check=True)
        subprocess.run(["launchctl", "enable", service], check=True)
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(agent)], check=True)
    except Exception:
        subprocess.run(["launchctl", "bootout", service], capture_output=True)
        if previous:
            agent.write_bytes(previous)
            if present:
                subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(agent)], check=True)
        else:
            agent.unlink(missing_ok=True)
        raise
    print(f"已改为访问唤醒；无请求、下载或其他后台任务时，空闲 {args.idle_ms // 1000} 秒退出。")


if __name__ == "__main__":
    main()
