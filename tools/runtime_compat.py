"""Compare ARM ELF ABI tags and versioned symbol evidence without guessing."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping

from tools.runtime_elf import ElfInfo


@dataclass(frozen=True)
class AbiRequirement:
    class_bits: int = 32
    little_endian: bool = True
    machine: str = "EM_ARM"
    eabi_version: int | None = 5
    float_abi: str | None = "hard"
    vfp_args: str | None = "vfp"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# F48 ROUTE runtime-compatibility metadata: ELF32 little-endian ARMv7-A
# EABI5 VFPv3-D16 hard-float.  This is a comparison target, not proof about
# any individual unobserved binary.
TARGET_ABI = AbiRequirement()


def _field_result(observed: Any, expected: Any) -> dict[str, Any]:
    if observed is None or expected is None:
        return {"expected": expected, "observed": observed, "status": "unknown"}
    if observed == expected:
        return {"expected": expected, "observed": observed, "status": "match"}
    return {"expected": expected, "observed": observed, "status": "mismatch"}


def compare_abi(info: ElfInfo, target: AbiRequirement = TARGET_ABI) -> dict[str, Any]:
    fields = {
        "class": _field_result(info.class_bits, target.class_bits),
        "endianness": _field_result(
            "little" if info.little_endian else "big",
            "little" if target.little_endian else "big",
        ),
        "machine": _field_result(info.machine, target.machine),
        "eabi_version": _field_result(info.eabi_version, target.eabi_version),
        "float_abi": _field_result(info.float_abi, target.float_abi),
        "vfp_args": _field_result(info.vfp_args, target.vfp_args),
    }
    statuses = {field["status"] for field in fields.values()}
    if "mismatch" in statuses:
        status = "mismatch"
    elif "unknown" in statuses:
        status = "unknown"
    else:
        status = "match"
    return {
        "target": target.to_dict(),
        "fields": fields,
        "arm_attributes_present": info.arm_attributes_present,
        "arm_attributes_error": info.arm_attributes_error,
        "status": status,
    }


def _normalize_labels(labels: Iterable[str]) -> tuple[str, ...]:
    result = sorted({str(label) for label in labels})
    return tuple(result)


def _normalize_mapping(
    values: Mapping[str, Iterable[str] | None] | None,
) -> dict[str, tuple[str, ...] | None]:
    normalized: dict[str, tuple[str, ...] | None] = {}
    for name in sorted(values or {}):
        labels = values[name]
        normalized[str(name)] = None if labels is None else _normalize_labels(labels)
    return normalized


def compare_versioned_symbols(
    *,
    observed_tags: Mapping[str, Iterable[str]] | None = None,
    required_versions: Mapping[str, Iterable[str] | None] | None = None,
    provided_definitions: Mapping[str, Iterable[str] | None] | None = None,
) -> dict[str, Any]:
    """Compare version labels only; observed tags are never treated as proof.

    ``observed_tags`` are kept separate and never satisfy a requirement.
    Missing provider evidence (``None``) stays ``unknown``; a provider with an
    explicit empty definition list does not provide the requested labels.
    """
    observed = {
        name: list(labels) for name, labels in _normalize_mapping(observed_tags).items()
    }
    required = _normalize_mapping(required_versions)
    provided = _normalize_mapping(provided_definitions)

    missing_providers: list[str] = []
    unknown_providers: list[str] = []
    missing_versions: dict[str, list[str]] = {}
    satisfied: dict[str, list[str]] = {}

    for provider, labels in sorted(required.items()):
        if provider not in provided:
            missing_providers.append(provider)
            continue
        provider_labels = provided[provider]
        if provider_labels is None:
            unknown_providers.append(provider)
            continue
        if labels is None:
            # Required labels themselves were not observed.
            unknown_providers.append(provider)
            continue
        required_set = set(labels)
        provided_set = set(provider_labels)
        missing = sorted(required_set - provided_set)
        if missing:
            missing_versions[provider] = missing
        satisfied[provider] = sorted(required_set & provided_set)

    if missing_providers or missing_versions:
        status = "mismatch"
    elif unknown_providers:
        status = "unknown"
    elif not required:
        status = "unknown"
    else:
        status = "match"

    return {
        "observed_tags": observed,
        "observed_tags_are_requirements": False,
        "required_versions": {
            name: None if labels is None else list(labels)
            for name, labels in required.items()
        },
        "provided_definitions": {
            name: None if labels is None else list(labels)
            for name, labels in provided.items()
        },
        "missing_providers": missing_providers,
        "unknown_providers": unknown_providers,
        "missing_versions": missing_versions,
        "satisfied_versions": satisfied,
        "status": status,
    }


def combine_status(statuses: Iterable[str]) -> str:
    values = set(statuses)
    if "mismatch" in values:
        return "mismatch"
    if "unknown" in values or not values:
        return "unknown"
    return "match"


def compare_elf_pair(
    subject: ElfInfo,
    provider: ElfInfo,
    *,
    target: AbiRequirement = TARGET_ABI,
    provider_name: str | None = None,
    observed_tags: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Compare one inspected ELF against the target and a chosen provider."""
    subject_abi = compare_abi(subject, target)
    provider_abi = compare_abi(provider, target)
    effective_name = provider_name or provider.soname
    if effective_name is None:
        versions = compare_versioned_symbols(
            observed_tags=observed_tags,
            required_versions=None,
            provided_definitions={},
        )
        versions["reason"] = "provider name/SONAME unknown"
    else:
        required = subject.required_versions.get(effective_name)
        versions = compare_versioned_symbols(
            observed_tags=observed_tags,
            required_versions=(
                {effective_name: required} if required is not None else None
            ),
            provided_definitions={effective_name: provider.provided_versions},
        )
    status = combine_status(
        [subject_abi["status"], provider_abi["status"], versions["status"]]
    )
    return {
        "provider_name": effective_name,
        "subject_abi": subject_abi,
        "provider_abi": provider_abi,
        "versions": versions,
        "status": status,
    }
