#!/usr/bin/env python3
"""
t3k.py - drive the board through the t3000 Windows bridge (adb over TCP).

    t3k.py shell 'uname -a'
    t3k.py push <linux-path> <board-path>
    t3k.py pull <board-path> <linux-dir>
    t3k.py bg '<board command>'        # detached, survives the adb shell exit

Linux paths under /local/mnt/workspace/yyj/develop_linux are translated to the
Z:\\yyj share that the Windows host sees.
"""
import argparse
import os
import sys

T3K = "/local/mnt/workspace/yyj/develop_linux/git-repository/Talos_repository/github/ai_agent/t3000/client"
sys.path.insert(0, T3K)
from linux_client import BridgeClient  # noqa: E402

LINUX_ROOT = "/local/mnt/workspace/yyj/develop_linux"
WIN_ROOT = "Z:\\yyj"


def win_path(p):
    p = os.path.realpath(p)
    if not p.startswith(LINUX_ROOT + "/"):
        sys.exit(f"{p} is not under {LINUX_ROOT}, the Windows host cannot see it")
    return WIN_ROOT + p[len(LINUX_ROOT):].replace("/", "\\")


def show(r):
    out = (r or {}).get("stdout", "") + (r or {}).get("stderr", "")
    sys.stdout.write(out if out.endswith("\n") or not out else out + "\n")
    return r or {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="10.64.68.116")
    ap.add_argument("--timeout", type=int, default=120)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shell")
    s.add_argument("command")
    s = sub.add_parser("bg")
    s.add_argument("command")
    s = sub.add_parser("push")
    s.add_argument("local")
    s.add_argument("remote")
    s = sub.add_parser("pull")
    s.add_argument("remote")
    s.add_argument("local")
    sub.add_parser("wait")
    a = ap.parse_args()

    c = BridgeClient(host=a.host, recv_timeout=a.timeout + 30)
    c.connect()
    try:
        if a.cmd == "shell":
            r = show(c.adb("shell " + a.command, timeout=a.timeout))
        elif a.cmd == "bg":
            # plain "cmd &" or setsid jobs die with the adb shell; start-stop-daemon -b survives
            r = show(c.adb("shell start-stop-daemon -S -b -x /bin/sh -- -c '" + a.command + "'",
                         timeout=a.timeout))
        elif a.cmd == "push":
            r = show(c.adb_push(win_path(a.local), a.remote, timeout=a.timeout))
        elif a.cmd == "pull":
            os.makedirs(a.local, exist_ok=True)
            os.chmod(a.local, 0o777)  # the Windows side cannot write 755 dirs
            r = show(c.adb_pull(a.remote, local=win_path(a.local), timeout=a.timeout))
        elif a.cmd == "wait":
            r = show(c.adb("wait-for-device", timeout=a.timeout))
    finally:
        c.disconnect()
    rc = r.get("returncode", 0 if r.get("status") == "ok" else 1)
    sys.exit(rc if isinstance(rc, int) else 0)


if __name__ == "__main__":
    main()
