"""Create the local Python environment, then check or run the camera controller."""
from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"
STAMP = ENV / "requirements.sha256"


def prepare():
    if not PYTHON.is_file():
        print("正在创建项目独立环境 .venv …")
        subprocess.run([sys.executable, "-I", "-m", "venv", str(ENV)], check=True)
    signature = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if not STAMP.is_file() or STAMP.read_text().strip() != signature:
        print("正在安装依赖。首次安装需要网络连接。")
        subprocess.run([str(PYTHON), "-I", "-m", "pip", "install", "--disable-pip-version-check",
                        "--only-binary=:all:", "-r", str(REQUIREMENTS)], check=True)
        STAMP.write_text(signature)


def health(port):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=3) as response:
        result = json.loads(response.read(1024))
    if (not isinstance(result, dict) or result.get("project") != "yk-pocket4"
            or result.get("can_delete") is not False or result.get("shared_only") is not True):
        raise ValueError("unrecognized service")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="read local service status only")
    mode.add_argument("--check", action="store_true", help="test locally without Bluetooth or cameras")
    parser.add_argument("--off", action="store_true", help="start without reconnecting the saved rig")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=8091)
    opts = parser.parse_args()
    if not 1 <= opts.port <= 65535:
        parser.error("端口范围 1–65535")
    if not (3, 10) <= sys.version_info[:2] <= (3, 14):
        sys.exit("请使用 Python 3.10–3.14，建议 3.13。")
    if opts.status:
        try:
            state = health(opts.port)
            print("服务正常 · 仅共享网络 · 禁止删除")
            if state["configured"]:
                print("录像待机 {ready}/3 · 录像中 {recording}/3 · 近期预览 {video}/3".format(**state))
            else:
                print("尚未配置三机，请在本机页面完成配对。")
        except (OSError, ValueError, KeyError):
            sys.exit("未检测到符合要求的 YK Pocket 4 服务，请核对端口和启动窗口。")
        return
    os.chdir(ROOT)
    os.umask(0o077)
    for var in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "OSMO_VIDEO_DUMP", "VIRTUAL_ENV"):
        os.environ.pop(var, None)
    os.environ["PYTHONNOUSERSITE"] = "1"
    os.environ["PYTHONUTF8"] = "1"
    prepare()
    if opts.check:
        subprocess.run([str(PYTHON), "-I", "-m", "pip", "check"], check=True)
        subprocess.run([str(PYTHON), "-m", "unittest", "discover", "-s", "tests", "-v"], check=True)
        print("部署自检通过。未连接相机，未开始录制。")
        return
    args = [str(PYTHON), "-u", "osmo_client.py", "--no-delete", "--port", str(opts.port)]
    if opts.no_browser:
        args.append("--no-browser")
    if opts.off:
        args.append("--off")
    print("仅本机访问。已禁用相机文件删除。请保持电脑唤醒和本窗口开启。")
    print("离开前确认三机停录，点 Disconnect，再按 Ctrl+C。")
    if os.name == "nt":
        sys.exit(subprocess.call(args))
    os.execv(str(PYTHON), args)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except KeyboardInterrupt:
        pass
