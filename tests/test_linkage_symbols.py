from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from elftools.elf.elffile import ELFFile

from tools.linkage_probes import (
    build_probe_matrix,
    build_symbol_cases,
    readelf_output,
)
from tools.linkage_symbols import (
    LinkageSymbolError,
    cross_check_with_readelf,
    parse_readelf_dynsyms,
    read_dynamic_symbols,
)


class LinkageSymbolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.matrix = build_probe_matrix(cls.base / "matrix")
        cls.cases = build_symbol_cases(cls.base / "symbols")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_consumer_undefined_provider_pairing_and_readelf_crosscheck(self) -> None:
        report = read_dynamic_symbols(self.matrix.consumer)
        self.assertIsNone(report.soname)
        self.assertEqual(report.interpreter, "/lib/ld-linux.so.3")
        self.assertEqual(report.required_provider_names, ("libtarget.so.1",))
        undefined = report.undefined_symbols
        self.assertEqual([symbol.name for symbol in undefined], ["target_symbol"])
        target = undefined[0]
        self.assertEqual(target.binding, "STB_GLOBAL")
        self.assertEqual(target.provider, "libtarget.so.1")
        self.assertEqual(target.version_name, "LIB_1.0")
        self.assertFalse(target.version_hidden)
        self.assertFalse(target.unversioned)
        self.assertTrue(target.version_known)
        self.assertIn("undefined", target.flags)
        self.assertIn("versioned", target.flags)
        cross = cross_check_with_readelf(
            report, readelf_output(self.matrix.consumer, arguments=("--wide", "--dyn-syms"))
        )
        self.assertTrue(cross["match"], cross)
        self.assertEqual(cross["reader_symbol_count"], 2)

    def test_provider_variants_label_and_symbol_pairing(self) -> None:
        matching = read_dynamic_symbols(self.matrix.libraries["matching"])
        self.assertEqual(matching.soname, "libtarget.so.1")
        self.assertEqual(matching.provided_versions, ("LIB_1.0",))
        self.assertEqual(
            {(symbol.name, symbol.version_name) for symbol in matching.defined_symbols},
            {("target_symbol", "LIB_1.0"), ("other_symbol", "LIB_1.0")},
        )
        wrong_version = read_dynamic_symbols(self.matrix.libraries["wrong_version"])
        self.assertEqual(wrong_version.provided_versions, ("LIB_2.0",))
        self.assertEqual(
            {(symbol.name, symbol.version_name) for symbol in wrong_version.defined_symbols},
            {("target_symbol", "LIB_2.0"), ("other_symbol", "LIB_2.0")},
        )
        wrong_symbol = read_dynamic_symbols(self.matrix.libraries["wrong_symbol"])
        self.assertEqual(wrong_symbol.provided_versions, ("LIB_1.0",))
        self.assertEqual(
            [(symbol.name, symbol.version_name) for symbol in wrong_symbol.defined_symbols],
            [("other_symbol", "LIB_1.0")],
        )
        for path in (
            self.matrix.libraries["matching"],
            self.matrix.libraries["wrong_version"],
            self.matrix.libraries["wrong_symbol"],
        ):
            report = read_dynamic_symbols(path)
            readelf_text = readelf_output(path, arguments=("--wide", "--dyn-syms"))
            cross = cross_check_with_readelf(report, readelf_text)
            self.assertTrue(cross["match"], (path.name, cross))

    def test_weak_hidden_unversioned_and_local_cases_are_explicit(self) -> None:
        versioned = read_dynamic_symbols(self.cases.versioned_library)
        by_name = {symbol.name: symbol for symbol in versioned.symbols}
        null_symbol = versioned.symbols[0]
        self.assertTrue(null_symbol.null_symbol)
        self.assertTrue(null_symbol.local)
        self.assertIn("null", null_symbol.flags)
        self.assertIn("local", null_symbol.flags)
        self.assertTrue(by_name["weak_export"].weak)
        self.assertEqual(by_name["weak_export"].binding, "STB_WEAK")
        self.assertIn("weak", by_name["weak_export"].flags)
        hidden = by_name["old_symbol"]
        self.assertTrue(hidden.version_hidden)
        self.assertIn("version_hidden", hidden.flags)
        self.assertIn(hidden, versioned.hidden_symbols)
        self.assertEqual(hidden.version_name, "LIB_1.0")
        self.assertFalse(by_name["new_symbol"].version_hidden)
        self.assertEqual(by_name["new_symbol"].version_name, "LIB_2.0")
        self.assertEqual(versioned.provided_versions, ("LIB_1.0", "LIB_2.0"))

        unversioned = read_dynamic_symbols(self.cases.unversioned_library)
        self.assertEqual(unversioned.provided_versions, ())
        for symbol in unversioned.defined_symbols:
            self.assertTrue(symbol.unversioned)
            self.assertIsNone(symbol.version_index)
            self.assertIsNone(symbol.version_name)
            self.assertTrue(symbol.version_known)
            self.assertIn("unversioned", symbol.flags)
        self.assertEqual(len(unversioned.unversioned_symbols), len(unversioned.symbols))

        weak_lib = read_dynamic_symbols(self.cases.weak_library)
        weak_optional = next(
            symbol for symbol in weak_lib.symbols if symbol.name == "optional_symbol"
        )
        self.assertTrue(weak_optional.weak)
        self.assertTrue(weak_optional.undefined)
        self.assertTrue(weak_optional.unversioned)
        self.assertIn("weak", weak_optional.flags)
        self.assertIn("undefined", weak_optional.flags)
        self.assertIn("unversioned", weak_optional.flags)
        for path in (
            self.cases.versioned_library,
            self.cases.unversioned_library,
            self.cases.weak_library,
        ):
            report = read_dynamic_symbols(path)
            readelf_text = readelf_output(path, arguments=("--wide", "--dyn-syms"))
            cross = cross_check_with_readelf(report, readelf_text)
            self.assertTrue(cross["match"], (path.name, cross))

    def test_local_version_index_is_explicit_and_excluded_from_exports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "libpatched.so.1"
            copy.write_bytes(self.matrix.libraries["matching"].read_bytes())
            with copy.open("rb") as stream:
                elf = ELFFile(stream)
                dynsym = elf.get_section_by_name(".dynsym")
                target_index = next(
                    index
                    for index in range(dynsym.num_symbols())
                    if dynsym.get_symbol(index).name == "other_symbol"
                )
                versym = elf.get_section_by_name(".gnu.version")
                version_offset = int(versym["sh_offset"]) + target_index * 2
            data = bytearray(copy.read_bytes())
            struct.pack_into("<H", data, version_offset, 0)
            copy.write_bytes(data)
            report = read_dynamic_symbols(copy)
            patched = next(
                symbol for symbol in report.symbols if symbol.name == "other_symbol"
            )
            self.assertTrue(patched.local)
            self.assertEqual(patched.version_index, 0)
            self.assertIn("local", patched.flags)
            self.assertNotIn(patched, report.defined_symbols)
            self.assertIn(patched, report.local_symbols)

    def test_parse_readelf_rows_and_invalid_inputs(self) -> None:
        output = readelf_output(self.matrix.consumer, arguments=("--wide", "--dyn-syms"))
        rows = parse_readelf_dynsyms(output)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["name"], "target_symbol")
        self.assertEqual(rows[1]["version_name"], "LIB_1.0")
        self.assertTrue(rows[1]["undefined"])

        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.elf"
            with self.assertRaises(LinkageSymbolError):
                read_dynamic_symbols(missing)
            bad = Path(folder) / "bad.elf"
            bad.write_bytes(b"not an ELF")
            with self.assertRaises(LinkageSymbolError):
                read_dynamic_symbols(bad)
            with self.assertRaises(LinkageSymbolError):
                read_dynamic_symbols(self.matrix.consumer, max_bytes=4)

    def test_reader_source_is_static_only(self) -> None:
        source = Path("tools/linkage_symbols.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "ctypes", "CDLL", "dlopen", "os.system", "Popen"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
