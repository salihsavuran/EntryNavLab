"""Offline environment inventory for visible ARM rendering and video checks.

Reads filesystem metadata and version commands only.  Never opens a display,
captures the desktop, fetches packages or modifies .lab/mesa or .lab/guest.
Distinguishes missing tools from tools that exist but fail.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

ENV_SCHEMA = "entrynav-display-env/v1"
MESA_ROOT_REL = ".lab/mesa/root"
GUEST_SYSROOT_REL = ".lab/guest/sysroot"
MESA_REQUIRED_PATHS = (
    "usr/include/EGL/egl.h",
    "usr/include/EGL/eglext.h",
    "usr/include/GLES2/gl2.h",
    "usr/include/GLES2/gl2ext.h",
    "usr/include/KHR/khrplatform.h",
    "usr/lib/arm-linux-gnueabihf/libEGL.so",
    "usr/lib/arm-linux-gnueabihf/libEGL.so.1",
    "usr/lib/arm-linux-gnueabihf/libGLESv2.so",
    "usr/lib/arm-linux-gnueabihf/libGLESv2.so.2",
    "usr/lib/arm-linux-gnueabihf/dri/swrast_dri.so",
    "usr/share/glvnd/egl_vendor.d/50_mesa.json",
    "lib/ld-linux-armhf.so.3",
    "lib/arm-linux-gnueabihf/ld-linux-armhf.so.3",
    "lib/arm-linux-gnueabihf/libc.so.6",
)
GUEST_REQUIRED_PATHS = (
    "lib/arm-linux-gnueabihf/ld-linux-armhf.so.3",
    "lib/arm-linux-gnueabihf/libc.so.6",
)
TOOL_SPECS = (
    ("clang", ("--version",)),
    ("ld_lld", ("--version",)),
    ("qemu_arm", ("--version",)),
    ("readelf", ("--version",)),
    ("ffmpeg", ("-version",)),
    ("ffprobe", ("-version",)),
)
TOOL_BINARIES = {
    "clang": "clang",
    "ld_lld": "ld.lld",
    "qemu_arm": "qemu-arm-static",
    "readelf": "readelf",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
}
REQUIRED_HEADLESS_TOOLS = ("clang", "ld_lld", "qemu_arm", "readelf", "ffmpeg", "ffprobe")


class DisplayEnvError(ValueError):
    """Raised for malformed environment probe inputs."""


def _sanitize(text: str, project_root: Path) -> str:
    root_text = str(project_root)
    if root_text in {"", ".", "/"}:
        return text
    return text.replace(root_text, "<project-root>")


def inspect_command(
    name: str,
    binary: str | None,
    args: tuple[str, ...] = ("--version",),
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout_s: float = 10.0,
    project_root: str | Path = ".",
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return present/missing/failed status plus a path-safe version line."""
    root = Path(project_root)
    if not binary or not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return {
            "name": name,
            "status": "missing",
            "binary": TOOL_BINARIES.get(name, name),
            "version": None,
            "returncode": None,
        }
    command_kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": timeout_s,
    }
    if env is not None:
        command_kwargs["env"] = env
    try:
        result = runner(
            [binary, *args],
            **command_kwargs,
        )
    except subprocess.TimeoutExpired:
        return {
            "name": name,
            "status": "failed",
            "binary": TOOL_BINARIES.get(name, name),
            "version": None,
            "returncode": None,
            "reason": "timeout",
        }
    except OSError as exc:
        return {
            "name": name,
            "status": "failed",
            "binary": TOOL_BINARIES.get(name, name),
            "version": None,
            "returncode": None,
            "reason": f"exec_error: {exc.strerror}",
        }
    output = (result.stdout or result.stderr or "").strip().splitlines()
    line = output[0].strip() if output else ""
    if result.returncode != 0:
        return {
            "name": name,
            "status": "failed",
            "binary": TOOL_BINARIES.get(name, name),
            "version": None,
            "returncode": result.returncode,
            "reason": "nonzero_exit",
            "diagnostic": _sanitize(line[:300], root),
        }
    return {
        "name": name,
        "status": "present",
        "binary": TOOL_BINARIES.get(name, name),
        "version": _sanitize(line, root),
        "returncode": 0,
    }


def _resolve_binary(
    tool: str,
    project_root: Path,
    which: Callable[[str], str | None],
    overrides: dict[str, str | None] | None,
) -> str | None:
    if overrides is not None and tool in overrides:
        return overrides[tool]
    preferred = project_root / ".lab/root/usr/bin" / TOOL_BINARIES[tool]
    if preferred.is_file() and os.access(preferred, os.X_OK):
        return str(preferred)
    return which(TOOL_BINARIES[tool])


def inspect_system_python_tk(
    python_path: str = "/usr/bin/python3",
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout_s: float = 10.0,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Import tkinter only (no Tk root/window/display connection)."""
    if not os.path.isfile(python_path) or not os.access(python_path, os.X_OK):
        return {
            "status": "missing",
            "reason": "system_python_missing",
            "python": None,
            "python_version": None,
            "tk_version": None,
        }
    command_kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": timeout_s,
    }
    if env is not None:
        command_kwargs["env"] = env
    try:
        result = runner(
            [
                python_path,
                "-c",
                "import sys, tkinter as tk; print(sys.version.split()[0], tk.TkVersion, tk.TclVersion)",
            ],
            **command_kwargs,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "failed",
            "reason": "timeout",
            "python": None,
            "python_version": None,
            "tk_version": None,
        }
    except OSError as exc:
        return {
            "status": "failed",
            "reason": f"exec_error: {exc.strerror}",
            "python": None,
            "python_version": None,
            "tk_version": None,
        }
    if result.returncode != 0:
        stderr = result.stderr or ""
        missing = (
            "ModuleNotFoundError" in stderr
            and "tkinter" in stderr
        )
        return {
            "status": "missing" if missing else "failed",
            "reason": "tkinter_module_missing" if missing else "import_failed",
            "python": None,
            "python_version": None,
            "tk_version": None,
            "returncode": result.returncode,
            "diagnostic": _sanitize(stderr.strip().splitlines()[-1][:300] if stderr.strip() else "", Path(".")),
        }
    parts = result.stdout.strip().split()
    if len(parts) < 3:
        return {
            "status": "failed",
            "reason": "unexpected_output",
            "python": None,
            "python_version": None,
            "tk_version": None,
        }
    return {
        "status": "present",
        "reason": None,
        "python": "system",
        "python_version": parts[0],
        "tk_version": parts[1],
        "tcl_version": parts[2],
    }


def inspect_tree(root: Path, required_paths: tuple[str, ...], label: str) -> dict[str, Any]:
    present: list[str] = []
    missing: list[str] = []
    if root.is_dir():
        for relative in required_paths:
            candidate = root / relative
            if candidate.exists():
                present.append(relative)
            else:
                missing.append(relative)
    else:
        missing = list(required_paths)
    return {
        "root": label,
        "present_on_disk": root.is_dir(),
        "required": list(required_paths),
        "present": sorted(present),
        "missing": sorted(missing),
        "complete": root.is_dir() and not missing,
    }


def inspect_display_environment(
    project_root: str | Path = ".",
    *,
    mesa_root: str | Path | None = None,
    guest_sysroot: str | Path | None = None,
    system_python: str = "/usr/bin/python3",
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[..., Any] = subprocess.run,
    tool_overrides: dict[str, str | None] | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Inspect separate Mesa/guest trees, host tools and system Python Tk."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise DisplayEnvError("timeout_s must be a positive number")
    root = Path(project_root).resolve()
    base_env = os.environ.copy()
    tool_bin = str(root / ".lab/root/usr/bin")
    tool_lib = str(root / ".lab/root/usr/lib64")
    base_env["PATH"] = tool_bin + os.pathsep + base_env.get("PATH", "")
    existing_lib = base_env.get("LD_LIBRARY_PATH", "")
    base_env["LD_LIBRARY_PATH"] = tool_lib + (os.pathsep + existing_lib if existing_lib else "")
    mesa_path = Path(mesa_root) if mesa_root is not None else root / MESA_ROOT_REL
    guest_path = Path(guest_sysroot) if guest_sysroot is not None else root / GUEST_SYSROOT_REL
    mesa = inspect_tree(mesa_path, MESA_REQUIRED_PATHS, MESA_ROOT_REL)
    guest = inspect_tree(guest_path, GUEST_REQUIRED_PATHS, GUEST_SYSROOT_REL)
    tools: dict[str, Any] = {}
    for name, args in TOOL_SPECS:
        binary = _resolve_binary(name, root, which, tool_overrides)
        tools[name] = inspect_command(
            name,
            binary,
            args,
            runner=runner,
            timeout_s=timeout_s,
            project_root=root,
            env=base_env,
        )
    tk = inspect_system_python_tk(
        system_python, runner=runner, timeout_s=timeout_s, env=base_env
    )
    missing_prerequisites: list[str] = []
    if not mesa["present_on_disk"]:
        missing_prerequisites.append(f"mesa_root:{MESA_ROOT_REL}")
    for relative in mesa["missing"]:
        missing_prerequisites.append(f"mesa:{relative}")
    if not guest["present_on_disk"]:
        missing_prerequisites.append(f"guest_sysroot:{GUEST_SYSROOT_REL}")
    for relative in guest["missing"]:
        missing_prerequisites.append(f"guest:{relative}")
    failed_tools: list[str] = []
    for name in REQUIRED_HEADLESS_TOOLS:
        status = tools[name]["status"]
        if status == "missing":
            missing_prerequisites.append(f"tool:{name}")
        elif status == "failed":
            failed_tools.append(f"tool:{name}")
    if tk["status"] == "missing":
        missing_prerequisites.append("gui:system_python_tkinter")
    elif tk["status"] == "failed":
        failed_tools.append("gui:system_python_tkinter")
    separate_roots = mesa_path.resolve() != guest_path.resolve() if mesa_path.exists() and guest_path.exists() else str(mesa_path) != str(guest_path)
    return {
        "schema": ENV_SCHEMA,
        "roots": {
            "mesa_root": MESA_ROOT_REL,
            "guest_sysroot": GUEST_SYSROOT_REL,
            "separate": separate_roots,
            "mesa_present": mesa["present_on_disk"],
            "guest_present": guest["present_on_disk"],
        },
        "mesa_tree": mesa,
        "guest_sysroot": guest,
        "tools": {name: tools[name] for name in sorted(tools)},
        "system_python_tk": tk,
        "missing_prerequisites": sorted(set(missing_prerequisites)),
        "failed_tools": sorted(set(failed_tools)),
        "ready_for_headless": bool(
            mesa["complete"]
            and guest["complete"]
            and not missing_prerequisites
            and not failed_tools
        ),
        "ready_for_gui": bool(
            mesa["complete"]
            and guest["complete"]
            and not missing_prerequisites
            and not failed_tools
            and tk["status"] == "present"
        ),
        "notes": [
            "Host runs only bounded commands; no display server is opened and no desktop screenshot is captured.",
            "ARM binaries are built on the host with the local cross Clang/LLD and executed only under qemu-arm-static with Mesa softpipe.",
            "Missing means the binary/path/module is absent; failed means it exists but the probe command/import failed.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.display_env",
        description="Inspect offline display/video tool environment.",
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--mesa-root")
    parser.add_argument("--guest-sysroot")
    args = parser.parse_args(argv)
    try:
        result = inspect_display_environment(
            args.project_root,
            mesa_root=args.mesa_root,
            guest_sysroot=args.guest_sysroot,
        )
    except DisplayEnvError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ready_for_headless"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
