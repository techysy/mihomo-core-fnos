#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Desktop 独立命令行入口（打包为 mihomoctl.exe / mihomoctl）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.normpath(os.path.join(HERE, "..", "app"))

for _p in (getattr(sys, "_MEIPASS", ""), APP_DIR, HERE):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)


def _load_ctl():
    try:
        import mihomoctl  # type: ignore  # noqa: E402
        return mihomoctl
    except ImportError:
        from importlib.machinery import SourceFileLoader
        from importlib.util import module_from_spec, spec_from_loader
        for base in (getattr(sys, "_MEIPASS", ""), APP_DIR, HERE):
            if not base:
                continue
            for name in ("mihomoctl.py", "mihomoctl"):
                cand = os.path.join(base, name)
                if os.path.isfile(cand):
                    loader = SourceFileLoader("mihomoctl", cand)
                    spec = spec_from_loader("mihomoctl", loader)
                    mod = module_from_spec(spec)
                    sys.modules["mihomoctl"] = mod
                    loader.exec_module(mod)
                    return mod
        raise


if __name__ == "__main__":
    sys.exit(_load_ctl().main())
