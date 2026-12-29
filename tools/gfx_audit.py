"""Audit taxonomy for offline graphics work.

Separates CPU software pixels from optional EGL initialization, GLES2 shader
draw and the out-of-scope original HMI.  No execution or load occurs here.
"""
from __future__ import annotations

from typing import Any

AUDIT_SCHEMA = "entrynav-gfx-audit/v1"


class GfxAuditError(ValueError):
    """Raised for unknown or malformed graphics outcome names."""


OUTCOMES: dict[str, dict[str, Any]] = {
    "cpu_pixels": {
        "status": "required_lab_path",
        "evidence_kind": "static AMD64-host-built ARMv7 probe writes deterministic RGBA8888 frame bytes; Python reference compares every pixel",
        "optional": False,
        "original_hmi": False,
    },
    "egl_initialization": {
        "status": "optional_requires_verified_arm_prerequisites",
        "evidence_kind": "headless surfaceless EGL display/config/context creation only when ARM headers, EGL/GLESv2 providers, loader, transitives and Mesa software driver are verified",
        "optional": True,
        "original_hmi": False,
    },
    "shader_draw": {
        "status": "optional_requires_verified_arm_prerequisites",
        "evidence_kind": "GLES2 shader compile/link/draw and glReadPixels interior-sample verification only when EGL prerequisites exist",
        "optional": True,
        "original_hmi": False,
    },
    "original_hmi": {
        "status": "out_of_scope",
        "evidence_kind": "original BMW EntryNav HMI never executed or claimed in this lab batch",
        "optional": False,
        "original_hmi": True,
    },
}

EXISTING_CHECKS = {
    "emulator/runtime/graphics_probe.c": (
        "optional 4x4 surfaceless EGL/GLES2 glClear + glReadPixels probe; "
        "constant pixel 4080c0ff with FNV-1a checksum; no X11/Wayland/display"
    ),
    "tools/runtime_graphics.py": (
        "header/library file-presence prerequisite scan (EGL/egl.h, GLES2/gl2.h, "
        "libEGL.so, libGLESv2.so, X11/XCB reporting), temp Clang/LLD build and "
        "qemu-arm-static run with timeout; no ABI/transitive/symbol inventory"
    ),
    "tools/linkage_graphics.py": (
        "static per-component EGL/GLESv2/X11 provider inventory with absent, "
        "unresolved_transitives, abi_mismatch and untested_rendering statuses; "
        "no header/driver check and no rendering"
    ),
}


def describe_audit() -> dict[str, Any]:
    return {
        "schema": AUDIT_SCHEMA,
        "existing_checks": dict(EXISTING_CHECKS),
        "outcomes": {
            name: dict(OUTCOMES[name]) for name in sorted(OUTCOMES)
        },
        "outcome_order": [
            "cpu_pixels",
            "egl_initialization",
            "shader_draw",
            "original_hmi",
        ],
        "host_dependencies": {
            "build_and_run": [
                "Clang",
                "LLD",
                "qemu-arm-static",
                "readelf",
                "Python venv with pyelftools",
            ],
            "forbidden": ["host display server from guest code", "original BMW binaries"],
        },
        "local_inventory": {
            "arm_sysroot": ".lab/guest/sysroot",
            "egl_glesv2_x11_providers": "absent",
            "arm_headers": "absent (no EGL/egl.h or GLES2/gl2.h in guest sysroot)",
            "mesa_software_driver": "absent",
            "host_headers": "absent (/usr/include/EGL/egl.h, GLES2/gl2.h, X11/Xlib.h)",
            "cpu_pixel_path_dependencies": "none beyond local Clang/LLD/qemu-arm-static",
        },
        "target_vs_host": {
            "target_arm_runtime": "ARMv7-A EABI5 hard-float static/dynamic probes on Debian glibc 2.36 lab sysroot",
            "host_side": "x86_64 host builds/inspects probes; never links host graphics libraries into ARM guest code",
        },
    }


def outcome(name: str) -> dict[str, Any]:
    if not isinstance(name, str) or name not in OUTCOMES:
        raise GfxAuditError(f"unknown graphics outcome: {name!r}")
    return dict(OUTCOMES[name])
