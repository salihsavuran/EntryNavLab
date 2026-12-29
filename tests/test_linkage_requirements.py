from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path

from tools.linkage_match import (
    LinkageMatchError,
    LinkageProvider,
    SymbolRequirement,
    match_requirements,
    provider_from_elf,
    requirements_from_report,
)
from tools.linkage_probes import build_probe_matrix, build_symbol_cases
from tools.linkage_symbols import DynamicSymbol, SymbolTableReport, read_dynamic_symbols

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/linkage/label_without_symbol.json"


def provider_from_fixture(entry: dict) -> LinkageProvider:
    symbols = []
    for index, item in enumerate(entry["symbols"], 1):
        version = item.get("version")
        binding = item.get("binding", "STB_GLOBAL")
        defined = bool(item.get("defined", True))
        symbols.append(
            DynamicSymbol(
                index=index,
                name=item["name"],
                binding=binding,
                symbol_type="STT_FUNC",
                visibility=item.get("visibility", "STV_DEFAULT"),
                section_index=9 if defined else "SHN_UNDEF",
                defined=defined,
                undefined=not defined,
                weak=binding == "STB_WEAK",
                local=binding == "STB_LOCAL" or bool(item.get("local", False)),
                visibility_hidden=item.get("visibility_hidden", False),
                version_hidden=bool(item.get("version_hidden", False)),
                unversioned=version is None,
                version_index=2 if version else 1,
                raw_version_index=2 if version else 1,
                version_name=version,
                provider=entry["name"],
                version_known=True,
                null_symbol=False,
                flags=(),
            )
        )
    report = SymbolTableReport(
        sha256=entry["identifier"],
        size=0,
        soname=entry["name"],
        interpreter=None,
        symbols=tuple(symbols),
        provided_versions=tuple(entry.get("provided_versions", [])),
        required_provider_names=(),
    )
    return LinkageProvider(
        name=entry["name"], identifier=entry["identifier"], report=report
    )


class LinkageRequirementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.matrix = build_probe_matrix(cls.base / "matrix")
        cls.cases = build_symbol_cases(cls.base / "symbols")
        cls.consumer_report = read_dynamic_symbols(cls.matrix.consumer)
        cls.requirements = requirements_from_report(cls.consumer_report)
        cls.matching = provider_from_elf(
            "libtarget.so.1", cls.matrix.libraries["matching"]
        )
        cls.wrong_version = provider_from_elf(
            "libtarget.so.1", cls.matrix.libraries["wrong_version"]
        )
        cls.wrong_symbol = provider_from_elf(
            "libtarget.so.1", cls.matrix.libraries["wrong_symbol"]
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_requirements_from_consumer_pair_provider_symbol_version(self) -> None:
        self.assertEqual(len(self.requirements), 1)
        requirement = self.requirements[0]
        self.assertEqual(requirement.provider, "libtarget.so.1")
        self.assertEqual(requirement.symbol, "target_symbol")
        self.assertEqual(requirement.version, "LIB_1.0")
        self.assertFalse(requirement.weak)
        self.assertFalse(requirement.unknown)

    def test_real_probe_matrix_static_predictions(self) -> None:
        matched = match_requirements(self.requirements, [self.matching])
        self.assertEqual(matched["summary"]["matched"], 1)
        result = matched["results"][0]
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["matched_provider"], self.matching.identifier)

        wrong_version = match_requirements(self.requirements, [self.wrong_version])
        self.assertEqual(wrong_version["summary"]["missing"], 1)
        self.assertEqual(
            wrong_version["summary"]["missing_reasons"]["version_missing"], 1
        )
        detail = wrong_version["results"][0]
        self.assertEqual(detail["status"], "missing")
        self.assertEqual(detail["reason"], "version_missing")
        self.assertEqual(detail["available_symbol_versions"], ["LIB_2.0"])

        wrong_symbol = match_requirements(self.requirements, [self.wrong_symbol])
        self.assertEqual(wrong_symbol["summary"]["missing"], 1)
        self.assertEqual(
            wrong_symbol["summary"]["missing_reasons"]["symbol_missing"], 1
        )
        detail = wrong_symbol["results"][0]
        self.assertEqual(detail["status"], "missing")
        self.assertEqual(detail["reason"], "symbol_missing")
        self.assertEqual(detail["available_symbol_versions"], [])
        self.assertEqual(self.wrong_symbol.report.provided_versions, ("LIB_1.0",))

        absent = match_requirements(self.requirements, [])
        self.assertEqual(absent["results"][0]["status"], "missing")
        self.assertEqual(absent["results"][0]["reason"], "provider_missing")

    def test_label_on_another_library_never_satisfies_requirement(self) -> None:
        other_name = LinkageProvider(
            name="libother.so.1",
            identifier="other-library",
            report=self.matching.report,
        )
        report = match_requirements(self.requirements, [other_name])
        self.assertEqual(report["summary"]["matched"], 0)
        self.assertEqual(report["summary"]["missing"], 1)
        self.assertEqual(report["results"][0]["reason"], "provider_missing")

        # A library with the right label on another symbol is also insufficient.
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        provider = provider_from_fixture(data["providers"][0])
        requirement_data = data["requirements"][0]
        requirement = SymbolRequirement(
            provider=requirement_data["provider"],
            symbol=requirement_data["symbol"],
            version=requirement_data["version"],
            weak=requirement_data["weak"],
        )
        fixture_report = match_requirements([requirement], [provider])
        self.assertEqual(fixture_report["results"][0]["status"], data["expected"]["status"])
        self.assertEqual(fixture_report["results"][0]["reason"], data["expected"]["reason"])
        self.assertEqual(fixture_report["summary"]["missing"], 1)

    def test_weak_optional_unknown_and_unversioned_cases(self) -> None:
        weak_requirement = SymbolRequirement(
            provider="libtarget.so.1",
            symbol="target_symbol",
            version="LIB_1.0",
            weak=True,
        )
        missing_weak = match_requirements([weak_requirement], [])
        self.assertEqual(missing_weak["summary"]["weak_optional"], 1)
        self.assertEqual(missing_weak["summary"]["missing"], 0)
        self.assertEqual(missing_weak["results"][0]["status"], "weak_optional")
        self.assertEqual(missing_weak["results"][0]["reason"], "provider_missing")

        resolved_weak = match_requirements([weak_requirement], [self.matching])
        self.assertEqual(resolved_weak["summary"]["matched"], 1)
        self.assertTrue(resolved_weak["results"][0]["weak"])

        weak_lib = read_dynamic_symbols(self.cases.weak_library)
        weak_reqs = requirements_from_report(weak_lib)
        self.assertEqual(len(weak_reqs), 1)
        self.assertTrue(weak_reqs[0].unknown)
        self.assertEqual(
            weak_reqs[0].unknown_reason,
            "unversioned_undefined_without_provider_binding",
        )
        unknown = match_requirements(weak_reqs, [self.matching])
        self.assertEqual(unknown["summary"]["unknown"], 1)
        self.assertEqual(unknown["results"][0]["status"], "unknown")
        unknown_none = match_requirements(
            [SymbolRequirement(provider=None, symbol="x", unknown=True)],
            [self.matching],
        )
        self.assertEqual(unknown_none["results"][0]["status"], "unknown")

        versioned_lib = provider_from_elf(
            "libsymbols.so.1", self.cases.versioned_library
        )
        unversioned_lib = provider_from_elf(
            "libunversioned.so.1", self.cases.unversioned_library
        )
        # A default @@ version satisfies an unversioned reference; hidden @
        # non-default version does not.
        unversioned_ref = SymbolRequirement(
            provider="libsymbols.so.1", symbol="new_symbol", version=None
        )
        self.assertEqual(
            match_requirements([unversioned_ref], [versioned_lib])["results"][0]["status"],
            "matched",
        )
        hidden_ref = SymbolRequirement(
            provider="libsymbols.so.1", symbol="old_symbol", version=None
        )
        hidden_result = match_requirements([hidden_ref], [versioned_lib])
        self.assertEqual(hidden_result["results"][0]["status"], "missing")
        self.assertEqual(hidden_result["results"][0]["reason"], "version_missing")

        wrong_version_req = SymbolRequirement(
            provider="libunversioned.so.1",
            symbol="target_symbol",
            version="LIB_1.0",
        )
        unversioned_result = match_requirements(
            [wrong_version_req], [unversioned_lib]
        )
        self.assertEqual(unversioned_result["results"][0]["status"], "missing")
        self.assertEqual(unversioned_result["results"][0]["reason"], "version_missing")
        self.assertEqual(
            unversioned_result["results"][0]["available_symbol_versions"],
            ["<unversioned>"],
        )
        unversioned_ok = match_requirements(
            [
                SymbolRequirement(
                    provider="libunversioned.so.1",
                    symbol="target_symbol",
                    version=None,
                )
            ],
            [unversioned_lib],
        )
        self.assertEqual(unversioned_ok["results"][0]["status"], "matched")

        weak_lib_provider = provider_from_elf(
            "libweakprobe.so.1", self.cases.weak_library
        )
        weak_optional = match_requirements(
            [
                SymbolRequirement(
                    provider="libweakprobe.so.1",
                    symbol="optional_symbol",
                    version=None,
                    weak=True,
                )
            ],
            [weak_lib_provider],
        )
        self.assertEqual(weak_optional["results"][0]["status"], "weak_optional")
        self.assertEqual(weak_optional["results"][0]["reason"], "symbol_missing")

    def test_duplicate_providers_and_shuffled_inputs_are_deterministic(self) -> None:
        duplicate_a = LinkageProvider(
            name="libtarget.so.1",
            identifier="dup-a",
            report=self.matching.report,
        )
        duplicate_b = LinkageProvider(
            name="libtarget.so.1",
            identifier="dup-b",
            report=self.matching.report,
        )
        ambiguous = match_requirements(
            self.requirements, [duplicate_b, duplicate_a]
        )
        self.assertEqual(ambiguous["summary"]["ambiguous"], 1)
        self.assertEqual(ambiguous["summary"]["matched"], 0)
        detail = ambiguous["results"][0]
        self.assertEqual(detail["status"], "ambiguous")
        self.assertEqual(detail["reason"], "multiple_matching_providers")
        self.assertEqual(detail["candidate_providers"], ["dup-a", "dup-b"])

        # If only one duplicate provider exports the requested symbol/version,
        # the symbol-level match is unambiguous.
        one_matches = LinkageProvider(
            name="libtarget.so.1",
            identifier="dup-wrong",
            report=self.wrong_symbol.report,
        )
        unique = match_requirements(
            self.requirements, [duplicate_a, one_matches]
        )
        self.assertEqual(unique["summary"]["matched"], 1)
        self.assertEqual(unique["results"][0]["matched_provider"], duplicate_a.identifier)

        # Both duplicate wrong-symbol providers lack the symbol.
        wrong_b = LinkageProvider(
            name="libtarget.so.1",
            identifier="wrong-b",
            report=self.wrong_symbol.report,
        )
        both_wrong = match_requirements(
            self.requirements,
            [
                LinkageProvider(
                    name="libtarget.so.1",
                    identifier="wrong-a",
                    report=self.wrong_symbol.report,
                ),
                wrong_b,
            ],
        )
        self.assertEqual(both_wrong["results"][0]["status"], "missing")
        self.assertEqual(both_wrong["results"][0]["reason"], "symbol_missing")

        requirements = [
            *self.requirements,
            SymbolRequirement(
                provider="libtarget.so.1",
                symbol="missing_symbol",
                version="LIB_1.0",
            ),
            SymbolRequirement(provider=None, symbol="unknown_symbol", unknown=True),
        ]
        providers = [self.matching, self.wrong_version, self.wrong_symbol, duplicate_a]
        baseline = match_requirements(requirements, providers)
        serialized = json.dumps(baseline, sort_keys=True)
        rng = random.Random(2026)
        for _ in range(5):
            shuffled_requirements = list(requirements)
            shuffled_providers = list(providers)
            rng.shuffle(shuffled_requirements)
            rng.shuffle(shuffled_providers)
            candidate = match_requirements(shuffled_requirements, shuffled_providers)
            self.assertEqual(json.dumps(candidate, sort_keys=True), serialized)
        self.assertEqual(baseline["summary"]["total"], len(requirements))
        self.assertEqual(
            baseline["summary"]["matched"]
            + baseline["summary"]["missing"]
            + baseline["summary"]["ambiguous"]
            + baseline["summary"]["weak_optional"]
            + baseline["summary"]["unknown"],
            baseline["summary"]["total"],
        )
        # Duplicate matching provider makes the real target requirement
        # ambiguous in this mixed set.
        target_result = next(
            row for row in baseline["results"] if row["symbol"] == "target_symbol"
        )
        self.assertEqual(target_result["status"], "ambiguous")

    def test_invalid_arguments_rejected(self) -> None:
        with self.assertRaises(LinkageMatchError):
            match_requirements([{}], [])  # type: ignore[list-item]
        with self.assertRaises(LinkageMatchError):
            match_requirements([], [object()])  # type: ignore[list-item]
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(LinkageMatchError):
                provider_from_elf("", self.matrix.libraries["matching"])


if __name__ == "__main__":
    unittest.main()
