"""Verify real launchd wake/idle/re-wake with an isolated empty library."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("需要 macOS launchd。")
    app = Path(__file__).resolve().parents[1]
    node = shutil.which("node")
    if not node:
        parser.error("需要 Node.js 24.12+。")
    label = f"com.zq.douyin-library-check-{os.getpid()}"
    service = f"gui/{os.getuid()}/{label}"
    report = {"isolated_library": True, "upstream_downloads": False, "idle_ms": 1500}
    with tempfile.TemporaryDirectory(prefix="dy-admin-lifecycle-") as directory:
        root = Path(directory)
        wrapper = root / "launchd-socket"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", '-DLISTEN_FD_ENV="LIBRARY_LISTEN_FD"',
                        str(app.parent / "viewer/deployment/launchd-socket.c"), "-o", str(wrapper)], check=True)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        config_file = root / "config.yml"
        config_file.write_text(json.dumps({"path": str(root / "media"), "database_path": str(root / "data/library.db")}))
        (root / "media").mkdir()
        agent = root / "service.plist"
        agent.write_bytes(plistlib.dumps({
            "Label": label, "ProgramArguments": [str(wrapper), node, str(app / "index.ts")],
            "WorkingDirectory": str(app.parents[1]), "ThrottleInterval": 1,
            "EnvironmentVariables": {"PORT": str(port), "IDLE_MS": "1500", "CONFIG_PATH": str(config_file), "LIBRARY_IO_AUDIT": "0"},
            "Sockets": {"Listener": {"SockFamily": "IPv4", "SockNodeName": "127.0.0.1", "SockServiceName": str(port)}},
            "StandardOutPath": str(root / "stdout.log"), "StandardErrorPath": str(root / "stderr.log"),
        }))

        def pid():
            result = subprocess.run(["launchctl", "print", service], capture_output=True, text=True)
            match = re.search(r"^\s*pid = (\d+)\s*$", result.stdout, re.M)
            return int(match[1]) if match else None

        def request():
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/catalog/update", timeout=10) as response:
                assert json.load(response)["state"] == "idle", "空库不应自动启动下载"
            current = pid()
            assert current, "访问后未出现服务进程"
            return current

        def wait_idle():
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if not pid():
                    return
                time.sleep(0.1)
            raise RuntimeError("空闲后服务进程没有退出")

        try:
            subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(agent)], check=True)
            assert pid() is None, "无访问时不应启动服务"
            report["initially_dormant"] = True
            report["first_pid"] = request()
            wait_idle()
            report["idle_exit"] = True
            report["second_pid"] = request()
            assert report["second_pid"] != report["first_pid"], "访问应启动新进程"
            report["rewake"] = True
            wait_idle()
            report["final_idle_exit"] = True
            report["passed"] = True
        except Exception:
            if (root / "stderr.log").exists():
                print((root / "stderr.log").read_text()[-4000:], file=sys.stderr)
            raise
        finally:
            subprocess.run(["launchctl", "bootout", service], capture_output=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
