"""Match symbol requirements per provider, symbol and exact version.

A requirement is only satisfied by a provider with the same provider name
(typically a NEEDED/verneed file name) that defines the requested exported
symbol with the required version pairing.  Version labels on another library
or on another symbol never satisfy a requirement.  Results are deterministic
for shuffled requirement/provider input order.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from tools.linkage_symbols import (
    DynamicSymbol,
    SymbolTableReport,
    read_dynamic_symbols,
)

MATCH_SCHEMA = "entrynav-linkage-match/v1"
MATCH_STATUSES = ("matched", "missing", "ambiguous", "weak_optional", "unknown")
MISSING_REASONS = ("provider_missing", "symbol_missing", "version_missing")


class LinkageMatchError(ValueError):
    """Raised for invalid matching inputs."""


@dataclass(frozen=True)
class SymbolRequirement:
    provider: str | None
    symbol: str | None
    version: str | None = None
    weak: bool = False
    unknown: bool = False
    unknown_reason: str | None = None

    def sort_key(self) -> tuple[Any, ...]:
        return (
            self.provider or "",
            self.symbol or "",
            self.version or "",
            bool(self.weak),
            bool(self.unknown),
            self.unknown_reason or "",
        )


@dataclass(frozen=True)
class LinkageProvider:
    """A provider library record; identifier avoids host paths in reports."""

    name: str
    identifier: str
    report: SymbolTableReport


def provider_from_elf(name: str, path: str | Path) -> LinkageProvider:
    if not isinstance(name, str) or not name:
        raise LinkageMatchError("provider name must be a non-empty string")
    report = read_dynamic_symbols(path)
    return LinkageProvider(name=name, identifier=report.sha256, report=report)


def requirements_from_report(
    report: SymbolTableReport,
) -> tuple[SymbolRequirement, ...]:
    """Extract deterministic requirements from undefined dynamic symbols."""
    if not isinstance(report, SymbolTableReport):
        raise LinkageMatchError("requirements_from_report requires SymbolTableReport")
    requirements: list[SymbolRequirement] = []
    for symbol in report.undefined_symbols:
        weak = symbol.weak
        if (
            symbol.provider is not None
            and symbol.version_name is not None
            and symbol.version_known
            and not symbol.unversioned
        ):
            requirements.append(
                SymbolRequirement(
                    provider=symbol.provider,
                    symbol=symbol.name,
                    version=symbol.version_name,
                    weak=weak,
                )
            )
        elif not symbol.version_known:
            requirements.append(
                SymbolRequirement(
                    provider=None,
                    symbol=symbol.name,
                    version=None,
                    weak=weak,
                    unknown=True,
                    unknown_reason="unknown_version_index",
                )
            )
        else:
            requirements.append(
                SymbolRequirement(
                    provider=None,
                    symbol=symbol.name,
                    version=None,
                    weak=weak,
                    unknown=True,
                    unknown_reason="unversioned_undefined_without_provider_binding",
                )
            )
    return tuple(sorted(set(requirements), key=lambda item: item.sort_key()))


def _defined_symbols(provider: LinkageProvider) -> tuple[DynamicSymbol, ...]:
    return provider.report.defined_symbols


def _symbol_matches_requirement(symbol: DynamicSymbol, requirement: SymbolRequirement) -> bool:
    if symbol.name != requirement.symbol or symbol.local or not symbol.defined:
        return False
    if not symbol.version_known:
        return False
    if requirement.version is not None:
        return (
            not symbol.unversioned
            and symbol.version_name == requirement.version
        )
    # An unversioned reference can bind an unversioned symbol or a default
    # (non-hidden) version, but not a hidden non-default version.
    return not symbol.version_hidden


def _result(
    requirement: SymbolRequirement,
    status: str,
    *,
    reason: str | None = None,
    candidate_providers: Iterable[str] = (),
    matched_provider: str | None = None,
    matched_symbol: DynamicSymbol | None = None,
    available_versions: Iterable[str] = (),
) -> dict[str, Any]:
    return {
        "provider": requirement.provider,
        "symbol": requirement.symbol,
        "version": requirement.version,
        "weak": bool(requirement.weak),
        "unknown": bool(requirement.unknown),
        "status": status,
        "reason": reason,
        "candidate_providers": sorted(candidate_providers),
        "matched_provider": matched_provider,
        "matched_symbol_version": (
            matched_symbol.version_name if matched_symbol is not None else None
        ),
        "matched_symbol_unversioned": (
            matched_symbol.unversioned if matched_symbol is not None else None
        ),
        "matched_symbol_hidden": (
            matched_symbol.version_hidden if matched_symbol is not None else None
        ),
        "available_symbol_versions": sorted(set(available_versions)),
    }


def match_requirements(
    requirements: Iterable[SymbolRequirement],
    providers: Iterable[LinkageProvider],
) -> dict[str, Any]:
    """Return a deterministic match report with separate failure categories."""
    requirement_list: list[SymbolRequirement] = []
    for requirement in requirements:
        if not isinstance(requirement, SymbolRequirement):
            raise LinkageMatchError("requirements must be SymbolRequirement instances")
        requirement_list.append(requirement)
    requirement_list.sort(key=lambda item: item.sort_key())

    provider_list: list[LinkageProvider] = []
    for provider in providers:
        if not isinstance(provider, LinkageProvider):
            raise LinkageMatchError("providers must be LinkageProvider instances")
        if not provider.name or not provider.identifier:
            raise LinkageMatchError("provider name and identifier must be non-empty")
        provider_list.append(provider)
    provider_list.sort(key=lambda item: (item.name, item.identifier))

    providers_by_name: dict[str, list[LinkageProvider]] = {}
    for provider in provider_list:
        providers_by_name.setdefault(provider.name, []).append(provider)

    results: list[dict[str, Any]] = []
    counts = {status: 0 for status in MATCH_STATUSES}
    missing_reason_counts = {reason: 0 for reason in MISSING_REASONS}
    for requirement in requirement_list:
        if (
            requirement.unknown
            or requirement.provider is None
            or requirement.symbol is None
            or not requirement.symbol
        ):
            status = "unknown"
            reason = requirement.unknown_reason or "requirement_evidence_unknown"
            results.append(
                _result(
                    requirement,
                    status,
                    reason=reason,
                )
            )
            counts[status] += 1
            continue
        group = providers_by_name.get(requirement.provider, [])
        if not group:
            status = "weak_optional" if requirement.weak else "missing"
            reason = "provider_missing"
            results.append(_result(requirement, status, reason=reason))
            counts[status] += 1
            if status == "missing":
                missing_reason_counts[reason] += 1
            continue

        matched: list[tuple[LinkageProvider, DynamicSymbol]] = []
        available_versions: list[str] = []
        any_same_name_symbol = False
        for provider in group:
            for symbol in _defined_symbols(provider):
                if symbol.name != requirement.symbol:
                    continue
                any_same_name_symbol = True
                if symbol.version_known:
                    available_versions.append(
                        symbol.version_name if symbol.version_name is not None else "<unversioned>"
                    )
                if _symbol_matches_requirement(symbol, requirement):
                    matched.append((provider, symbol))
        # A provider may expose duplicate symbol entries; keep one match per
        # provider record but preserve distinct provider identities.
        unique_matches: dict[str, tuple[LinkageProvider, DynamicSymbol]] = {}
        for provider, symbol in matched:
            unique_matches.setdefault(provider.identifier, (provider, symbol))
        match_list = [unique_matches[key] for key in sorted(unique_matches)]
        if len(match_list) > 1:
            status = "ambiguous"
            results.append(
                _result(
                    requirement,
                    status,
                    reason="multiple_matching_providers",
                    candidate_providers=[provider.identifier for provider, _ in match_list],
                    available_versions=available_versions,
                )
            )
            counts[status] += 1
            continue
        if len(match_list) == 1:
            provider, symbol = match_list[0]
            status = "matched"
            results.append(
                _result(
                    requirement,
                    status,
                    matched_provider=provider.identifier,
                    matched_symbol=symbol,
                    available_versions=available_versions,
                )
            )
            counts[status] += 1
            continue

        if any_same_name_symbol:
            reason = "version_missing"
        else:
            reason = "symbol_missing"
        status = "weak_optional" if requirement.weak else "missing"
        results.append(
            _result(
                requirement,
                status,
                reason=reason,
                available_versions=available_versions,
            )
        )
        counts[status] += 1
        if status == "missing":
            missing_reason_counts[reason] += 1

    return {
        "schema": MATCH_SCHEMA,
        "summary": {
            **counts,
            "missing_reasons": missing_reason_counts,
            "total": len(results),
        },
        "results": results,
    }
