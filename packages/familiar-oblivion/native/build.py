#!/usr/bin/env python3
"""Build FamiliarTelemetry for Windows and run its formatter test under Wine."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def fetch_dependencies() -> None:
    cache = ROOT / ".deps"
    cache.mkdir(exist_ok=True)
    with (ROOT / "deps.toml").open("rb") as pins:
        dependencies = tomllib.load(pins)

    for name, pin in dependencies.items():
        checkout = cache / name
        if checkout.exists():
            verify_commit(checkout, pin["commit"])
            continue

        with tempfile.TemporaryDirectory(dir=cache, prefix=f"{name}-") as staging:
            source = Path(staging) / name
            subprocess.run(["git", "clone", "--no-checkout", pin["url"], source], check=True)
            subprocess.run(["git", "-C", source, "checkout", "--detach", pin["commit"]], check=True)
            if pin.get("submodules"):
                subprocess.run(
                    ["git", "-C", source, "submodule", "update", "--init", "--recursive"],
                    check=True,
                )
            verify_commit(source, pin["commit"])
            source.rename(checkout)


def verify_commit(checkout: Path, expected: str) -> None:
    sha = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    if sha != expected:
        raise ValueError(f"{checkout} is at {sha}, expected {expected}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xwin", type=Path, default=Path.home() / ".local/share/xwin")
    parser.add_argument("--clean", action="store_true", help="remove build/ before building")
    args = parser.parse_args()

    build = ROOT / "build"
    try:
        if args.clean and build.exists():
            shutil.rmtree(build)
        fetch_dependencies()
        subprocess.run(
            [
                "cmake",
                "-S",
                ROOT,
                "-B",
                build,
                "-G",
                "Ninja",
                f"-DCMAKE_TOOLCHAIN_FILE={ROOT / 'cmake/clang-cl-xwin.cmake'}",
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DXWIN_ROOT={args.xwin.expanduser().resolve()}",
            ],
            check=True,
        )
        subprocess.run(["cmake", "--build", build], check=True)

        env = os.environ.copy()
        env["WINEPREFIX"] = str(build / "wine")
        env.setdefault("WINEDEBUG", "-all")
        subprocess.run(["wine", build / "formatter_test.exe"], env=env, check=True, timeout=120)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"FamiliarTelemetry build failed: {error}", file=sys.stderr)
        return 1

    print(f"Built {build / 'FamiliarTelemetry.dll'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
