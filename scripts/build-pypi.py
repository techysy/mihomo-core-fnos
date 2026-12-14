#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同步共享源码到 mihomo_core/_vendor/ 并构建 PyPI sdist + wheel。"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "mihomo_core", "_vendor")

FILES = [
    ("app/status_server.py", "status_server.py"),
    ("app/core_manager.py", "core_manager.py"),
    ("app/mihomoctl", "mihomoctl.py"),
    ("app/GPL-3.0.txt", "GPL-3.0.txt"),
    ("desktop/tray_core.py", "tray_core.py"),
    ("desktop/tray_app.py", "tray_app.py"),
    ("desktop/icon.png", "icon.png"),
    ("desktop/icon-tray-on.png", "icon-tray-on.png"),
    ("desktop/icon-tray-off.png", "icon-tray-off.png"),
    ("desktop/icon-template.png", "icon-template.png"),
]


def stage_vendor():
    if os.path.isdir(VENDOR):
        shutil.rmtree(VENDOR)
    os.makedirs(VENDOR, exist_ok=True)
    for src_rel, dst_name in FILES:
        src = os.path.join(ROOT, src_rel)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(VENDOR, dst_name))


def main():
    stage_vendor()
    if "--stage-only" in sys.argv:
        print("Staged vendor files in", VENDOR)
        return 0
    try:
        subprocess.check_call([sys.executable, "-m", "build", ROOT])
    finally:
        if "--keep-vendor" not in sys.argv and os.path.isdir(VENDOR):
            shutil.rmtree(VENDOR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
