"""Compiles the native module with zig and adds it to the wheel.

Set ASSPROF_TARGET to one of the keys of TARGETS to build for another platform.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import sysconfig
from importlib.metadata import distribution
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

# Wheel platform tag -> zig target
TARGETS = {
    "win_amd64": "x86_64-windows-gnu",
    "win_arm64": "aarch64-windows-gnu",
    # The oldest glibc that pyzed-ui has wheels for.
    "manylinux_2_28_x86_64": "x86_64-linux-gnu.2.28",
    "manylinux_2_28_aarch64": "aarch64-linux-gnu.2.28",
    "macosx_13_0_x86_64": "x86_64-macos.13.0",
    "macosx_13_0_arm64": "aarch64-macos.13.0",
}


def host_target() -> str | None:
    """The entry of TARGETS for this machine, or None if there is none."""
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(platform.machine().lower())
    if arch is None:
        return None
    if sys.platform == "win32":
        # Not the machine: 64-bit x86 Python also runs on ARM.
        return {"win-amd64": "win_amd64", "win-arm64": "win_arm64"}.get(sysconfig.get_platform())
    if sys.platform == "darwin":
        return f"macosx_13_0_{'arm64' if arch == 'aarch64' else arch}"
    if sys.platform == "linux" and platform.libc_ver()[0] == "glibc":
        return f"manylinux_2_28_{arch}"
    return None


class NativeBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        native = Path(self.root, "native")
        subprocess.run([sys.executable, str(native / "fetch_sources.py")], check=True)
        # The sdist only needs the sources.
        if self.target_name != "wheel":
            return

        target = os.environ.get("ASSPROF_TARGET") or host_target()
        if target is not None and target not in TARGETS:
            raise ValueError(f"unknown ASSPROF_TARGET {target!r}, expected one of: {', '.join(TARGETS)}")

        module = self._compile(native, target)
        platform_tag = target or sysconfig.get_platform().replace("-", "_").replace(".", "_")
        build_data["pure_python"] = False
        build_data["tag"] = f"cp312-abi3-{platform_tag}"

        if version == "editable":
            shutil.copy2(module, Path(self.root, "src", "ass_profiler", module.name))
        else:
            build_data["force_include"][str(module)] = f"ass_profiler/{module.name}"
            # `license-files` is evaluated before the sources are there.
            for name, path in self._licenses(native).items():
                build_data["extra_metadata"][str(path)] = f"licenses/{name}"

    def _licenses(self, native: Path) -> dict[str, Path]:
        """Of everything that is linked into the module."""
        import nanobind

        deps = native / "deps"
        nanobind_license = next(file for file in distribution("nanobind").files or () if file.name == "LICENSE")
        return {
            "libass.txt": deps / "libass" / "COPYING",
            "freetype.txt": deps / "freetype" / "docs" / "FTL.TXT",
            "harfbuzz.txt": deps / "harfbuzz" / "COPYING",
            "fribidi.txt": deps / "fribidi" / "COPYING",
            "libunibreak.txt": deps / "libunibreak" / "LICENCE",
            "nanobind.txt": Path(str(nanobind_license.locate())),
            # Part of nanobind, which only has the license in the header itself.
            "robin_map.h": Path(nanobind.include_dir()).parent / "ext" / "robin_map" / "include" / "tsl" / "robin_map.h",
        }

    def _compile(self, native: Path, target: str | None) -> Path:
        import nanobind

        name = target or "native"
        output = native / "zig-out" / name
        command = [
            *(sys.executable, "-m", "ziglang", "build"),
            *("--prefix", str(output)),
            # Separate caches allow building several targets at the same time.
            *("--cache-dir", str(native / ".zig-cache" / name)),
            f"-Dnanobind={Path(nanobind.include_dir()).parent}",
            "-Doptimize=fast",
            "-Dcpu=baseline",
        ]
        if target:
            command.append(f"-Dtarget={TARGETS[target]}")
        if target and target.startswith("macosx"):
            command += self._macos_options()

        self.app.display_info(f"Compiling the native module for {name}")
        subprocess.run(command, cwd=native, check=True)
        return next(output.glob("_native.*"))

    def _macos_options(self) -> list[str]:
        if sys.platform != "darwin":
            self.app.display_warning("Core Text needs the macOS SDK. This wheel will not find fonts installed on the system.")
            return ["-Dsystem-fonts=false"]
        sdk = subprocess.run(["xcrun", "--show-sdk-path"], check=True, capture_output=True, text=True).stdout.strip()
        return [f"-Dmacos-sdk={sdk}"]
