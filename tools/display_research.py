"""Separated local research notes for future GENIVI LayerManager display work.

Only names/observations already present in local repository research notes are
recorded.  Interface signatures, IPC protocols, target versions, compatibility
and service behavior remain explicitly unknown.  This module defines no real
IPC, service client, BMW IDs or compatibility claim.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

RESEARCH_SCHEMA = "entrynav-display-research/v1"
SOURCE_TYPES = {"web_reference", "local_research_note", "reported_external_metadata"}
EVIDENCE_LEVELS = {"REPORTED", "CONFIRMED_IN_LOCAL_NOTES"}


class DisplayResearchError(ValueError):
    """Raised for malformed or over-claiming research models."""


OBSERVED_NAMES: list[dict[str, Any]] = [
    {
        "name": "LayerManagerService",
        "kind": "binary/service name",
        "reported_location": "/usr/bin/LayerManagerService",
        "reported_scope": "SWFL 00002465 / 130.026.001 Early Video external report; target 100.011.001/110.005.011 not verified",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/findings.jsonl",
            "knowledge/tables.md",
        ],
        "notes": "File/service existence is externally REPORTED; target-base presence, version and ABI are unknown.",
    },
    {
        "name": "libLayerManagerCommands.so",
        "kind": "shared library name",
        "reported_location": "/usr/lib/libLayerManagerCommands.so",
        "reported_scope": "SWFL 00002465 / 130.026.001 external report; headers/ABI missing",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/tables.md",
        ],
        "notes": "Only the name/path and broad LayerManager/WAL ecosystem role are noted.",
    },
    {
        "name": "libLayerManagerGraphicGLESv2.so",
        "kind": "shared library name",
        "reported_location": "/usr/lib/libLayerManagerGraphicGLESv2.so",
        "reported_scope": "SWFL 00002465 / 130.026.001 external report; GLESv2 backend ABI/build relation unknown",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/tables.md",
        ],
        "notes": "Reported GLESv2 backend name; interface and integration details are not present locally.",
    },
    {
        "name": "libTegra2Renderer.so",
        "kind": "shared library name",
        "reported_location": "/usr/lib/layermanager/renderer/libTegra2Renderer.so",
        "reported_scope": "External report and earlystarter path note; SoC/GPU/ABI mapping unresolved",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/tables.md",
        ],
        "notes": "Name does not establish a compatible renderer for the target lab or physical SoC.",
    },
    {
        "name": "libwal2d.so",
        "kind": "shared library name",
        "reported_location": "/usr/lib/libwal2d.so",
        "reported_scope": "SWFL 00002465 / 130.026.001 external report; file absent from update corpus",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/tables.md",
        ],
        "notes": "Local notes report DT_NEEDED relationships to libilmClient.so, libGLESv2.so, libX11.so.6 and libEGL.so; no local binary exists.",
    },
    {
        "name": "libilmClient.so",
        "kind": "shared library name",
        "reported_location": "/usr/lib/libilmClient.so",
        "reported_scope": "SWFL 00002465 / 130.026.001 external report; API/ABI unknown",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/tables.md",
        ],
        "notes": "Reported as a dependency of libwal2d.so; no headers, symbols or IPC layout locally.",
    },
    {
        "name": "org.genivi.layermanagementservice",
        "kind": "reported D-Bus service name",
        "reported_location": None,
        "reported_scope": "External SWFL 00002465 note quoted in local acquisition matrix; exact target service/unit name and interfaces unverified",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/findings.jsonl",
            "knowledge/tables.md",
        ],
        "notes": "Only the reported service name string is recorded; no introspection, method/signal signature, permissions or live endpoint is claimed.",
    },
    {
        "name": "/etc/lmparameters.par",
        "kind": "reported configuration file path",
        "reported_location": "/etc/lmparameters.par",
        "reported_scope": "External note associates it with 800x480/1280x480 parameters; format and keys unknown",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
            "knowledge/tables.md",
        ],
        "notes": "Display geometry values are reported externally; schema, layer rights and parsing format are not locally available.",
    },
    {
        "name": "LayerManager.service",
        "kind": "reported service/unit name",
        "reported_location": None,
        "reported_scope": "External boot/service ordering note (after videoserver.service); target ordering unverified",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/dependency-matrix.json",
        ],
        "notes": "Startup dependencies and real lifecycle behavior remain unknown.",
    },
    {
        "name": "GENIVI gdp-hmi reference controller",
        "kind": "public open-source concept reference",
        "reported_location": None,
        "reported_scope": "Public reference for surface/focus concepts only; no EntryNav1 binary/ABI compatibility proven",
        "evidence_level": "REPORTED",
        "source_files": [
            "docs/hmi-acquisition-matrix.md",
            "knowledge/hmi-acquisition-matrix.json",
            "knowledge/sources.json",
            "knowledge/tables.md",
        ],
        "notes": "Concept reference only; not downloaded or executed in this lab batch.",
    },
]

UNKNOWN_INTERFACES: list[dict[str, Any]] = [
    {
        "id": "LM-UNK-01",
        "area": "version_and_abi",
        "unknown": "Exact LayerManager/library version, symbol/ABI and target-base availability for SWFL 100.011.001 / software 110.005.011.",
    },
    {
        "id": "LM-UNK-02",
        "area": "dbus_contract",
        "unknown": "D-Bus object paths, interfaces, method/signal names, argument/return signatures, authentication and permission policy for the reported service name.",
    },
    {
        "id": "LM-UNK-03",
        "area": "configuration_schema",
        "unknown": "lmparameters.par format, keys, display/layer allocation semantics and display rights.",
    },
    {
        "id": "LM-UNK-04",
        "area": "graphics_integration",
        "unknown": "How LayerManager interacts with EGL/GLESv2/X11 buffers, shared memory formats, stride/orientation, alpha/z-order rules and renderer backend (including libLayerManagerGraphicGLESv2/libTegra2Renderer).",
    },
    {
        "id": "LM-UNK-05",
        "area": "surface_lifecycle",
        "unknown": "Surface creation/destruction/crop/destination/focus/input protocols, error handling and recovery behavior.",
    },
    {
        "id": "LM-UNK-06",
        "area": "service_lifecycle",
        "unknown": "Actual unit/service dependencies, startup order, readiness checks, timeouts and cleanup semantics on the target base.",
    },
    {
        "id": "LM-UNK-07",
        "area": "compatibility",
        "unknown": "Whether any GENIVI gdp-hmi reference or public reverse-engineering note is ABI-/protocol-compatible with the target EntryNav1 software and hardware.",
    },
]

OPEN_QUESTIONS: list[dict[str, str]] = [
    {
        "id": "RQ-LM-01",
        "question": "Which authorized target-base package/partition provides LayerManagerService and its libraries/headers for the target software?",
        "needed_evidence": "Authorized package manifest with version, ABI/headers and provenance.",
    },
    {
        "id": "RQ-LM-02",
        "question": "Can the reported D-Bus service name be verified and introspected in a lawful target environment without guessing methods?",
        "needed_evidence": "Actual service introspection/exported object documentation or authorized headers.",
    },
    {
        "id": "RQ-LM-03",
        "question": "What is the real lmparameters.par schema and display/layer allocation behavior?",
        "needed_evidence": "Authorized sample config, parser docs or observed behavior on the target base.",
    },
    {
        "id": "RQ-LM-04",
        "question": "Which buffer/graphics integration path and renderer ABI are used by the target LayerManager and HMI?",
        "needed_evidence": "Authorized headers/binaries, symbols, documented EGL/GLES integration and static ABI analysis within legal constraints.",
    },
    {
        "id": "RQ-LM-05",
        "question": "Which parts of the reported service/boot ordering are required for a lab display service?",
        "needed_evidence": "Observed target service definitions/logs from an authorized environment.",
    },
]

RESEARCH_POLICY = {
    "real_ipc_implemented": False,
    "service_client_implemented": False,
    "invented_bmw_ids": False,
    "invented_protocol_or_methods": False,
    "original_hmi_executed": False,
    "bmw_compatibility_claimed": False,
    "external_messages_or_uploads": False,
}


def validate_research_model(model: dict[str, Any], *, project_root: str | Path = ".") -> dict[str, Any]:
    """Validate separation of observed names and unknown interfaces."""
    if not isinstance(model, dict):
        raise DisplayResearchError("research model must be a dict")
    required = {"schema", "observed_names", "unknown_interfaces", "open_questions", "policy", "notes"}
    missing = sorted(required - set(model))
    if missing:
        raise DisplayResearchError(f"model missing fields: {missing}")
    if model["schema"] != RESEARCH_SCHEMA:
        raise DisplayResearchError("unsupported research schema")
    policy = model["policy"]
    if not isinstance(policy, dict):
        raise DisplayResearchError("policy must be a dict")
    for key in (
        "real_ipc_implemented",
        "service_client_implemented",
        "invented_bmw_ids",
        "invented_protocol_or_methods",
        "original_hmi_executed",
        "bmw_compatibility_claimed",
        "external_messages_or_uploads",
    ):
        if key not in policy or policy[key] is not False:
            raise DisplayResearchError(f"policy must explicitly be false: {key}")
    observed = model["observed_names"]
    if not isinstance(observed, list) or not observed:
        raise DisplayResearchError("observed_names must be non-empty")
    root = Path(project_root)
    seen_names: set[str] = set()
    source_count = 0
    for index, entry in enumerate(observed):
        if not isinstance(entry, dict):
            raise DisplayResearchError(f"observed_names[{index}] must be dict")
        for field in ("name", "kind", "reported_scope", "evidence_level", "source_files", "notes"):
            if field not in entry or not entry[field]:
                raise DisplayResearchError(f"observed entry missing {field}")
        name = entry["name"]
        if not isinstance(name, str):
            raise DisplayResearchError("observed name must be string")
        if name in seen_names:
            raise DisplayResearchError(f"duplicate observed name: {name}")
        seen_names.add(name)
        if entry["evidence_level"] not in EVIDENCE_LEVELS:
            raise DisplayResearchError(f"invalid evidence level for {name}")
        if entry["kind"] not in {"binary/service name", "shared library name", "reported D-Bus service name", "reported configuration file path", "reported service/unit name", "public open-source concept reference"}:
            if "concept" not in str(entry["kind"]):
                raise DisplayResearchError(f"unexpected observed kind for {name}")
        for forbidden_key in ("method_signatures", "dbus_methods", "wire_protocol", "api_header"):
            if forbidden_key in entry and entry[forbidden_key]:
                raise DisplayResearchError(
                    f"observed entry {name} contains fabricated interface field {forbidden_key}"
                )
        sources = entry["source_files"]
        if not isinstance(sources, list) or not sources:
            raise DisplayResearchError(f"observed entry {name} needs source_files")
        for relative in sources:
            source_path = root / relative
            if not source_path.is_file():
                raise DisplayResearchError(f"missing local source file: {relative}")
            source_count += 1
    unknown = model["unknown_interfaces"]
    if not isinstance(unknown, list) or len(unknown) < 4:
        raise DisplayResearchError("unknown_interfaces must explicitly list unknowns")
    unknown_ids: set[str] = set()
    for item in unknown:
        if not isinstance(item, dict):
            raise DisplayResearchError("unknown interface entry must be dict")
        for field in ("id", "area", "unknown"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise DisplayResearchError(f"unknown interface missing {field}")
        if item["id"] in unknown_ids:
            raise DisplayResearchError(f"duplicate unknown id {item['id']}")
        unknown_ids.add(item["id"])
    questions = model["open_questions"]
    if not isinstance(questions, list) or len(questions) < 4:
        raise DisplayResearchError("open_questions must be explicit")
    for question in questions:
        if not isinstance(question, dict) or not all(
            isinstance(question.get(key), str) and question[key].strip()
            for key in ("id", "question", "needed_evidence")
        ):
            raise DisplayResearchError("malformed open question")
    return {
        "ok": True,
        "schema": RESEARCH_SCHEMA,
        "observed_name_count": len(observed),
        "unknown_interface_count": len(unknown),
        "open_question_count": len(questions),
        "local_source_reference_count": source_count,
        "policy": dict(policy),
    }


def describe_research_model(*, project_root: str | Path = ".") -> dict[str, Any]:
    model = {
        "schema": RESEARCH_SCHEMA,
        "observed_names": copy.deepcopy(OBSERVED_NAMES),
        "unknown_interfaces": copy.deepcopy(UNKNOWN_INTERFACES),
        "open_questions": copy.deepcopy(OPEN_QUESTIONS),
        "policy": copy.deepcopy(RESEARCH_POLICY),
        "notes": [
            "Observed names are external/local-note REPORTED observations, not verified target interfaces.",
            "No D-Bus method signatures, IPC wire protocol, BMW identifiers or compatibility claims are invented.",
            "Public GENIVI gdp-hmi is cited as a concept reference only and was not downloaded or executed.",
            "Real LayerManager service/client behavior requires separately authorized target evidence.",
        ],
    }
    validate_research_model(model, project_root=project_root)
    return model
