# -*- coding: utf-8 -*-
"""Детерминированная сборка исполняемого набора 0.5 в новый пустой каталог.

Запускает все модули генератора по порядку и запрещает сборку в непустой каталог,
чтобы исключить тихое дублирование строк в _registry.jsonl и inventory.jsonl.
"""
import argparse
import os
import subprocess
import sys

IGNORED_ENTRIES = frozenset({".DS_Store"})

MODULES = (
    "init_nodes",
    "init_e2e",
    "main_orch",
    "main_local",
    "main_e2e",
    "system",
    "v05_nodes",
    "v05_e2e_system",
    "v05_chains",
    "v05_packages",
    "readmes",
)


def build_clean(out_dir, python_executable=None):
    out_path = os.path.abspath(out_dir)
    if os.path.exists(out_path):
        if not os.path.isdir(out_path):
            raise ValueError("Target output path exists and is not a directory: %s" % out_path)
        entries = [name for name in os.listdir(out_path) if name not in IGNORED_ENTRIES]
        if entries:
            raise ValueError(
                "Target output directory is not empty: %s. "
                "Every build MUST target a new empty directory to prevent duplicate rows in _registry.jsonl."
                % out_path
            )
    else:
        os.makedirs(out_path, exist_ok=True)

    gen_dir = os.path.dirname(os.path.abspath(__file__))
    py = python_executable or sys.executable
    env = dict(os.environ)
    env["EVAL_OUT"] = out_path
    for mod in MODULES:
        script = os.path.join(gen_dir, "%s.py" % mod)
        subprocess.run([py, script], env=env, check=True)
    return out_path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build Stackhand 0.5 executable eval tree into a fresh empty directory.")
    parser.add_argument(
        "out_dir",
        nargs="?",
        default=os.environ.get("EVAL_OUT"),
        help="Path to a new empty output directory (defaults to EVAL_OUT env var).",
    )
    args = parser.parse_args(argv)
    if not args.out_dir:
        parser.error("Provide out_dir argument or set EVAL_OUT.")
    out_path = build_clean(args.out_dir)
    print("build complete: %s" % out_path)


if __name__ == "__main__":
    main()
