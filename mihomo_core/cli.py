#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mihomo-core PyPI / CLI 统一入口。

支持：
  mihomo-core                 启动托管内核 + Web 状态页/MetaCubeXD 反代（默认本机，可用 --allow-lan）
  mihomo-core tray            启动桌面托盘（需安装 mihomo-core[tray]）
  mihomo-core install-core    在线下载对应平台的最新 mihomo 内核与内置面板到数据目录
  mihomo-core ctl <args>      转调 mihomoctl 管理命令
"""
import argparse
import os
import sys


def _setup_vendor_path():
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(pkg_dir)
    cands = [
        os.path.join(pkg_dir, "_vendor"),
        os.path.join(repo_root, "app"),
        os.path.join(repo_root, "desktop"),
    ]
    for c in cands:
        if os.path.isdir(c) and c not in sys.path:
            sys.path.insert(0, c)


def _ensure_first_run_assets(S, CM):
    """PyPI 安装不含原生内核二进制：首次启动时自动从上游下载内核与面板到 DATA_DIR。"""
    os.makedirs(S.DATA_DIR, exist_ok=True)
    if not S.CORE_BIN:
        print("未检测到 mihomo 内核二进制，正在下载适配当前平台的最新版本…")
        res = S.do_update_core()
        print(res.get("message") or ("下载成功" if res.get("ok") else "下载失败"))
        S.CORE_BIN = S.find_core_binary()
    if not S.panel_installed():
        copied, _ = S.seed_panel_files()
        if not copied:
            print("正在下载内置 MetaCubeXD 面板…")
            pres = S.do_update_panel()
            print(pres.get("message") or "")


def _load_mihomoctl():
    _setup_vendor_path()
    try:
        import mihomoctl  # type: ignore  # noqa: E402
        return mihomoctl
    except ImportError:
        from importlib.machinery import SourceFileLoader
        from importlib.util import module_from_spec, spec_from_loader
        pkg_dir = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(pkg_dir)
        for cand in (
            os.path.join(pkg_dir, "_vendor", "mihomoctl.py"),
            os.path.join(repo_root, "app", "mihomoctl"),
        ):
            if os.path.isfile(cand):
                loader = SourceFileLoader("mihomoctl", cand)
                spec = spec_from_loader("mihomoctl", loader)
                mod = module_from_spec(spec)
                sys.modules["mihomoctl"] = mod
                loader.exec_module(mod)
                return mod
        raise


def ctl_main(argv=None):
    return _load_mihomoctl().main(argv)


def main(argv=None):
    _setup_vendor_path()
    ap = argparse.ArgumentParser(
        prog="mihomo-core",
        description="Mihomo Core 全平台服务与托盘管理器",
    )
    ap.add_argument("action", nargs="?", default="run",
                    choices=["run", "tray", "install-core", "ctl", "version"],
                    help="run(默认启动服务) | tray(托盘) | install-core(下载内核与面板) | ctl(命令行) | version")
    ap.add_argument("--data-dir", default="", help="覆盖数据目录")
    ap.add_argument("--allow-lan", action="store_true", help="允许局域网连接（绑定 0.0.0.0）")
    ap.add_argument("--port", type=int, default=0, help="状态页端口（默认 9092）")
    ap.add_argument("--proxy-port", type=int, default=0, help="混合代理端口（默认 7890）")
    ap.add_argument("--api-port", type=int, default=0, help="Clash API 端口（默认 9090）")
    args, rest = ap.parse_known_args(argv)

    if args.action == "ctl":
        return ctl_main(rest)

    if args.data_dir:
        os.environ["MIHOMO_DATA_DIR"] = args.data_dir
    if args.port:
        os.environ["MIHOMO_STATUS_PORT"] = str(args.port)
    if args.proxy_port:
        os.environ["MIHOMO_PROXY_PORT"] = str(args.proxy_port)
    if args.api_port:
        os.environ["MIHOMO_API_PORT"] = str(args.api_port)
    if args.allow_lan:
        os.environ["MIHOMO_ALLOW_LAN"] = "1"
        os.environ["MIHOMO_BIND_HOST"] = "0.0.0.0"
    elif "MIHOMO_BIND_HOST" not in os.environ:
        os.environ["MIHOMO_ALLOW_LAN"] = "0"
        os.environ["MIHOMO_BIND_HOST"] = "127.0.0.1"

    os.environ.setdefault("MIHOMO_MANAGE_CORE", "1")
    os.environ.setdefault("MIHOMO_INSTALL_CHANNEL", "pypi")

    if args.action == "tray":
        try:
            import tray_app  # type: ignore  # noqa: E402
        except ImportError as e:
            print("启动托盘失败（%s）。请安装托盘依赖：pip install \"mihomo-core[tray]\"" % e,
                  file=sys.stderr)
            return 1
        return tray_app.main(rest)

    import core_manager as CM  # type: ignore  # noqa: E402
    import status_server as S  # type: ignore  # noqa: E402

    if args.action == "version":
        print("mihomo-core v%s (%s/%s, data=%s)" % (
            S.APP_VERSION, CM.core_os(), S.core_arch(), S.DATA_DIR
        ))
        return 0

    if args.action == "install-core":
        _ensure_first_run_assets(S, CM)
        return 0 if S.CORE_BIN else 1

    _ensure_first_run_assets(S, CM)
    print("Mihomo Core 状态页: http://%s:%s/  |  MetaCubeXD: http://%s:%s/ui/" % (
        S.BIND_HOST if S.BIND_HOST != "0.0.0.0" else "127.0.0.1", S.PORT,
        S.BIND_HOST if S.BIND_HOST != "0.0.0.0" else "127.0.0.1", S.PORT,
    ))
    S.main(["--manage-core"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
