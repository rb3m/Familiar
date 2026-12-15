#!/usr/bin/env python3
"""Build FamiliarSubnautica.dll (BepInEx 5 plugin) with `dotnet build -c Release`."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "FamiliarSubnautica.csproj"
DLL_NAME = "FamiliarSubnautica.dll"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--game-managed-dir",
        type=Path,
        help="compile against this Subnautica_Data/Managed, not the Subnautica.GameLibs package",
    )
    parser.add_argument("--clean", action="store_true", help="remove bin/, obj/ and build/ first")
    args = parser.parse_args()

    if shutil.which("dotnet") is None:
        print("dotnet SDK not found on PATH; install it (e.g. `sudo dnf install dotnet-sdk-9.0`)")
        return 1
    build = ROOT / "build"
    if args.clean:
        for name in ("bin", "obj", "build"):
            shutil.rmtree(ROOT / name, ignore_errors=True)
    command = ["dotnet", "build", str(PROJECT), "-c", "Release", "--nologo"]
    if args.game_managed_dir:
        command.append(f"-p:GameManagedDir={args.game_managed_dir.expanduser()}")
    if subprocess.run(command, check=False).returncode != 0:
        return 1
    built = ROOT / "bin" / "Release" / "net472" / DLL_NAME
    if not built.is_file():
        print(f"Build reported success but {built} is missing.")
        return 1
    build.mkdir(exist_ok=True)
    shutil.copy2(built, build / DLL_NAME)
    print(f"Built {build / DLL_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
