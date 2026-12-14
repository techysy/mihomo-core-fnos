#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从模板渲染 Homebrew Formula 与 winget manifests 到 packaging/out/。"""
import argparse
import datetime
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "packaging")


def _extract_win_sha(sums_path, version):
    want = ("MihomoCore-Win-Setup-%s-x64.exe" % version).lower()
    with open(sums_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line.strip())
            if m and m.group(2).lower() == want:
                return m.group(1).upper()
    return ""


def render(version, win_sha, src_sha, out_dir=None, date_str=None):
    out = out_dir or os.path.join(PKG, "out")
    hb_out = os.path.join(out, "homebrew")
    wg_out = os.path.join(out, "winget", "manifests", "t", "techysy", "MihomoCore", version)
    os.makedirs(hb_out, exist_ok=True)
    os.makedirs(wg_out, exist_ok=True)

    repls = {
        "@@VERSION@@": version,
        "@@WIN_SHA256@@": (win_sha or "0" * 64).upper(),
        "@@SRC_SHA256@@": (src_sha or "0" * 64).lower(),
        "@@DATE@@": date_str or datetime.date.today().isoformat(),
    }

    def apply(src, dst):
        txt = open(src, encoding="utf-8").read()
        for k, v in repls.items():
            txt = txt.replace(k, v)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)

    apply(os.path.join(PKG, "homebrew", "mihomo-core.rb.tmpl"),
          os.path.join(hb_out, "mihomo-core.rb"))
    for fname in (
        "techysy.MihomoCore.yaml",
        "techysy.MihomoCore.installer.yaml",
        "techysy.MihomoCore.locale.en-US.yaml",
        "techysy.MihomoCore.locale.zh-CN.yaml",
    ):
        apply(os.path.join(PKG, "winget", fname + ".tmpl"), os.path.join(wg_out, fname))
    return hb_out, wg_out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render Homebrew & winget manifests")
    ap.add_argument("--version", required=True)
    ap.add_argument("--win-sha256", default="")
    ap.add_argument("--sums-desktop", default="")
    ap.add_argument("--src-sha256", default="")
    ap.add_argument("--out-dir", default="")
    args = ap.parse_args(argv)

    win_sha = args.win_sha256
    if not win_sha and args.sums_desktop and os.path.isfile(args.sums_desktop):
        win_sha = _extract_win_sha(args.sums_desktop, args.version)
    hb_out, wg_out = render(args.version, win_sha, args.src_sha256, args.out_dir or None)
    print("Rendered Homebrew:", hb_out)
    print("Rendered winget  :", wg_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
