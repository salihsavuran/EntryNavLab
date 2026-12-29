"""Structured plan for a separate future ARM graphics sysroot.

This module is documentation/validation only.  It performs no fetch, install,
extraction or filesystem mutation and deliberately does not touch the current
read-only lab guest sysroot.
"""
from __future__ import annotations

import copy
from typing import Any

PLAN_SCHEMA = "entrynav-gfx-sysroot-plan/v1"
REQUIRED_ARTIFACT_FIELDS = (
    "component",
    "description",
    "architecture",
    "source_requirement",
    "provenance_requirement",
    "digest_requirement",
    "licensing_requirement",
    "accepted_evidence",
    "missing_evidence",
)

FUTURE_SYSROOT_PLAN: dict[str, Any] = {
    "schema": PLAN_SCHEMA,
    "status": "planned_not_created",
    "current_lab_sysroot": ".lab/guest/sysroot",
    "proposed_future_sysroot": ".lab/gfx-sysroot-future",
    "separation_required": True,
    "current_sysroot_must_remain_unchanged": True,
    "fetching_or_installing_in_lab": False,
    "target_platform": {
        "architecture": "ARMv7-A EABI5 little-endian hard-float (armhf)",
        "runtime_baseline": "matching Debian glibc 2.36 armhf lab guest sysroot",
        "notes": "No host headers, libraries, objects or display libraries may be copied into the future ARM sysroot.",
    },
    "acceptance_requirements": {
        "manifest": "Every imported file recorded with guest path, size, SHA-256, symlink target and origin package/component.",
        "provenance": "Offline source archive or repository snapshot identified by name, version, Debian revision and acquisition record; hashes of imported archives retained.",
        "architecture": "Every ELF must pass ARMv7-A EABI5 hard-float VFP ABI comparison; host objects, unsupported architectures, root escapes and ambiguous providers are rejected.",
        "digest": "SHA-256 required for each archive, file and generated sysroot manifest; verification reproducible without network.",
        "licensing": "Upstream and Debian copyright/license texts retained for every package; obligations reviewed before distribution.",
        "separation": "Future sysroot lives separately and never modifies or overlays the current .lab/guest/sysroot.",
        "validation": "tools.gfx_prereq must report all required categories available with no rejections before any optional EGL run.",
    },
    "artifacts": [
        {
            "component": "arm_headers",
            "description": "ARM matching EGL/GLES2/KHR headers required to compile the optional probe.",
            "architecture": "ARMv7-A EABI5 hard-float armhf include tree, glibc 2.36 compatible",
            "source_requirement": "Exact upstream/package source for EGL/egl.h, GLES2/gl2.h, KHR/khrplatform.h and supporting EGL extension headers; never host /usr/include copies.",
            "provenance_requirement": "Package name/version/Debian revision and offline import record; include complete header package origin.",
            "digest_requirement": "SHA-256 for each header file and for the header manifest.",
            "licensing_requirement": "Upstream license plus Debian copyright/license files retained and identified.",
            "accepted_evidence": [
                "Offline package archive digest and origin record",
                "Header manifest with guest path, size, SHA-256 and symlink chain",
                "License/copyright text present and referenced",
            ],
            "missing_evidence": [
                "No ARM EGL/egl.h, GLES2/gl2.h, KHR/khrplatform.h or EGL/eglext.h in current lab sysroot",
                "No source package name/version, provenance record, file digests or license bundle for future headers",
            ],
        },
        {
            "component": "link_names",
            "description": "ARM linker names libEGL.so and libGLESv2.so for local build linking.",
            "architecture": "ARMv7-A EABI5 hard-float ELF32 little-endian",
            "source_requirement": "Development package providing link names matching the chosen ARM runtime provider versions.",
            "provenance_requirement": "Development package identity, version, repository snapshot and offline import record.",
            "digest_requirement": "SHA-256 of each dev file and resolved target; record symlink targets and package archive hash.",
            "licensing_requirement": "License/copyright for development package and referenced runtime provider retained.",
            "accepted_evidence": [
                "Offline dev package provenance and archive digest",
                "Resolved symlink chain and SHA-256 manifest",
                "ARM ABI and SONAME verification via tools.gfx_prereq",
            ],
            "missing_evidence": [
                "No libEGL.so or libGLESv2.so link-name provider in current lab sysroot",
                "No matching development package provenance, digest or licensing record",
            ],
        },
        {
            "component": "runtime_sonames",
            "description": "ARM runtime providers libEGL.so.1 and libGLESv2.so.2 with verified DT_SONAME.",
            "architecture": "ARMv7-A EABI5 hard-float ELF32 little-endian",
            "source_requirement": "Exact ARM runtime package version selected for the separate sysroot; no host or ambiguous provider.",
            "provenance_requirement": "Runtime package name/version/Debian revision, offline archive digest and import record.",
            "digest_requirement": "SHA-256 of each runtime ELF and package archive; manifest includes SONAME and needed entries.",
            "licensing_requirement": "Runtime and implementation licenses/copyright texts retained and redistribution obligations reviewed.",
            "accepted_evidence": [
                "Runtime provider manifest with SONAME, ABI match and SHA-256",
                "Offline package archive provenance and digest",
                "Transitive closure resolved within the separate sysroot",
            ],
            "missing_evidence": [
                "No libEGL.so.1 or libGLESv2.so.2 provider in current lab sysroot",
                "No verified runtime package version, provenance, digests or licensing files",
            ],
        },
        {
            "component": "loader_and_base_runtime",
            "description": "ARM loader and minimal glibc runtime closure required by the graphics providers.",
            "architecture": "ARMv7-A EABI5 hard-float armhf loader/glibc matching lab target",
            "source_requirement": "Exact ARM loader/glibc packages consistent with existing lab ARMv7 hard-float runtime baseline.",
            "provenance_requirement": "Package names, versions, Debian revisions and offline source records; no host loader substitution.",
            "digest_requirement": "SHA-256 for loader, libraries and full manifest; symlink targets preserved.",
            "licensing_requirement": "glibc/LGPL/GPL license texts and Debian copyright files retained with source offer obligations reviewed.",
            "accepted_evidence": [
                "Loader ABI verified as ARM EABI5 hard-float",
                "Complete transitive closure manifest with digests and licensing files",
                "Separate sysroot path confirmed outside current lab sysroot",
            ],
            "missing_evidence": [
                "Current lab sysroot has an ARM loader, but no future-sysroot package/provenance/digest/license manifest",
                "No verified copied closure for optional graphics providers in a separate sysroot",
            ],
        },
        {
            "component": "mesa_software_driver",
            "description": "Mesa software rendering driver (for example swrast_dri.so or equivalent) for headless surfaceless rendering.",
            "architecture": "ARMv7-A EABI5 hard-float ELF32 little-endian",
            "source_requirement": "Exact ARM Mesa package/version providing the software driver and its matching build options.",
            "provenance_requirement": "Mesa package name/version/Debian revision, architecture, offline archive digest and import record.",
            "digest_requirement": "SHA-256 of driver ELF, package archive and all driver dependencies.",
            "licensing_requirement": "Mesa and dependency licenses/copyright texts retained; LGPL/MIT and other obligations reviewed.",
            "accepted_evidence": [
                "ARM ABI match and complete transitive closure for software driver",
                "Verified software driver path in ARM DRI directory",
                "Provenance, digest and license bundle recorded",
            ],
            "missing_evidence": [
                "No swrast_dri.so, kms_swrast_dri.so or libgallium_dri.so in current lab sysroot",
                "No Mesa version, build options, provenance, digests or licensing evidence",
            ],
        },
        {
            "component": "transitive_dependencies",
            "description": "All non-base runtime dependencies needed by EGL, GLESv2 and the software driver (for example util/loader libraries actually observed in DT_NEEDED closure).",
            "architecture": "ARMv7-A EABI5 hard-float ELF32 little-endian",
            "source_requirement": "Packages providing every observed DT_NEEDED dependency for the chosen ARM EGL/GLESv2/Mesa versions.",
            "provenance_requirement": "Package identity/version/provenance for each transitive provider, derived from observed ELF closure not guesses.",
            "digest_requirement": "SHA-256 per provider plus manifest of the full closure.",
            "licensing_requirement": "License/copyright retained for every transitive package; obligations reviewed.",
            "accepted_evidence": [
                "tools.gfx_prereq transitives section reports no missing/ambiguous dependencies or ABI mismatches",
                "Closure manifest with digests, provenance and licensing references",
            ],
            "missing_evidence": [
                "No EGL/GLESv2 provider exists locally, so no observed ARM transitive closure exists",
                "No dependency package versions, provenance, digests or licenses recorded",
            ],
        },
    ],
    "global_missing_evidence": [
        "Current lab sysroot has no ARM EGL/GLES2 headers or link names.",
        "Current lab sysroot has no EGL/GLESv2 runtime SONAME providers or Mesa software driver.",
        "No offline source package list with exact versions/Debian revisions for the future graphics sysroot.",
        "No provenance records (offline archive/repository snapshot identity and import record) for future graphics packages.",
        "No archive/file SHA-256 digests or generated sysroot manifest for future packages.",
        "No licensing/copyright bundle or redistribution review for future graphics packages.",
        "No observed complete transitive dependency closure for EGL/GLESv2/Mesa on ARM.",
        "No independent verification that a future separate sysroot passes tools.gfx_prereq with zero blockers.",
    ],
    "forbidden_now": [
        "Fetching packages or headers from network",
        "Installing packages or modifying the host system",
        "Modifying, overlaying or replacing .lab/guest/sysroot",
        "Copying host headers/libraries into an ARM sysroot",
        "Claiming GPU acceleration or original BMW HMI compatibility",
    ],
}


class GfxSysrootPlanError(ValueError):
    """Raised for malformed future graphics sysroot plans."""


def validate_sysroot_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Validate plan structure and separation/licensing/digest requirements."""
    if not isinstance(plan, dict):
        raise GfxSysrootPlanError("plan must be a dict")
    required_top = {
        "schema",
        "status",
        "current_lab_sysroot",
        "proposed_future_sysroot",
        "separation_required",
        "current_sysroot_must_remain_unchanged",
        "fetching_or_installing_in_lab",
        "target_platform",
        "acceptance_requirements",
        "artifacts",
        "global_missing_evidence",
        "forbidden_now",
    }
    missing = sorted(required_top - set(plan))
    if missing:
        raise GfxSysrootPlanError(f"plan missing fields: {missing}")
    if plan["schema"] != PLAN_SCHEMA:
        raise GfxSysrootPlanError(f"unsupported plan schema: {plan['schema']!r}")
    if plan["separation_required"] is not True:
        raise GfxSysrootPlanError("future sysroot must be separate")
    if plan["current_sysroot_must_remain_unchanged"] is not True:
        raise GfxSysrootPlanError("current sysroot must remain unchanged")
    if plan["fetching_or_installing_in_lab"] is not False:
        raise GfxSysrootPlanError("fetching/installing in this lab batch is forbidden")
    if plan["proposed_future_sysroot"] == plan["current_lab_sysroot"]:
        raise GfxSysrootPlanError("future sysroot path must differ from current sysroot")
    if not isinstance(plan["proposed_future_sysroot"], str) or not plan[
        "proposed_future_sysroot"
    ].startswith(".lab/"):
        raise GfxSysrootPlanError("proposed future sysroot must be a separate .lab/ path")
    platform = plan["target_platform"]
    if not isinstance(platform, dict) or "ARMv7" not in str(
        platform.get("architecture", "")
    ) or "hard-float" not in str(platform.get("architecture", "")):
        raise GfxSysrootPlanError("target platform must declare ARMv7 hard-float")
    acceptance = plan["acceptance_requirements"]
    if not isinstance(acceptance, dict):
        raise GfxSysrootPlanError("acceptance_requirements must be a dict")
    for key in ("manifest", "provenance", "architecture", "digest", "licensing", "separation", "validation"):
        if not isinstance(acceptance.get(key), str) or not acceptance[key].strip():
            raise GfxSysrootPlanError(f"acceptance requirement missing: {key}")
    artifacts = plan["artifacts"]
    if not isinstance(artifacts, list) or not artifacts:
        raise GfxSysrootPlanError("artifacts must be a non-empty list")
    seen_components: set[str] = set()
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            raise GfxSysrootPlanError(f"artifact[{index}] must be a dict")
        missing_fields = [
            field for field in REQUIRED_ARTIFACT_FIELDS if field not in artifact
        ]
        if missing_fields:
            raise GfxSysrootPlanError(
                f"artifact[{index}] missing fields: {missing_fields}"
            )
        component = artifact["component"]
        if not isinstance(component, str) or not component:
            raise GfxSysrootPlanError(f"artifact[{index}] has invalid component")
        if component in seen_components:
            raise GfxSysrootPlanError(f"duplicate component: {component}")
        seen_components.add(component)
        for field in REQUIRED_ARTIFACT_FIELDS:
            if field in ("accepted_evidence", "missing_evidence"):
                value = artifact[field]
                if not isinstance(value, list) or not all(
                    isinstance(item, str) and item.strip() for item in value
                ):
                    raise GfxSysrootPlanError(
                        f"artifact {component} field {field} must be list of strings"
                    )
            elif not isinstance(artifact[field], str) or not artifact[field].strip():
                raise GfxSysrootPlanError(
                    f"artifact {component} field {field} must be non-empty string"
                )
        if "SHA-256" not in artifact["digest_requirement"]:
            raise GfxSysrootPlanError(
                f"artifact {component} digest requirement must specify SHA-256"
            )
        if "licens" not in artifact["licensing_requirement"].lower():
            raise GfxSysrootPlanError(
                f"artifact {component} licensing requirement must mention licensing"
            )
    global_missing = plan["global_missing_evidence"]
    if not isinstance(global_missing, list) or not global_missing or not all(
        isinstance(item, str) and item.strip() for item in global_missing
    ):
        raise GfxSysrootPlanError("global_missing_evidence must be explicit non-empty strings")
    forbidden = plan["forbidden_now"]
    if not isinstance(forbidden, list) or not forbidden:
        raise GfxSysrootPlanError("forbidden_now must be non-empty")
    return {
        "ok": True,
        "schema": PLAN_SCHEMA,
        "artifact_components": [a["component"] for a in artifacts],
        "global_missing_evidence_count": len(global_missing),
        "fetching_or_installing_in_lab": False,
    }


def describe_sysroot_plan() -> dict[str, Any]:
    """Return a copy of the validated future sysroot plan."""
    plan = copy.deepcopy(FUTURE_SYSROOT_PLAN)
    validate_sysroot_plan(plan)
    return plan
