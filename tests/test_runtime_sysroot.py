from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tools.runtime_sysroot import (
    BrokenSymlink,
    InvalidGuestPath,
    MissingGuestPath,
    SymlinkCycle,
    SysrootEscape,
    SysrootError,
    SysrootResolver,
)


class SysrootResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "root"
        (self.root / "lib").mkdir(parents=True)
        (self.root / "usr/lib").mkdir(parents=True)
        (self.root / "etc").mkdir()
        (self.root / "lib/libreal.so.1").write_bytes(b"real")
        (self.root / "lib/sub").mkdir()
        (self.root / "lib/sub/libnested.so.1").write_bytes(b"nested")
        (self.root / "usr/lib/usrreal.so.1").write_bytes(b"usr")
        (self.root / "etc/passwd").write_text("synthetic-root", encoding="utf-8")
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "secret").write_text("outside", encoding="utf-8")
        self.resolver = SysrootResolver(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_relative_and_guest_absolute_symlinks_stay_inside_root(self) -> None:
        os.symlink("libreal.so.1", self.root / "lib/relative.so")
        os.symlink("/usr/lib/usrreal.so.1", self.root / "lib/absolute.so")
        os.symlink("/etc/passwd", self.root / "lib/rootetc.so")
        os.symlink("../usr/lib", self.root / "lib/subdir")

        relative = self.resolver.resolve("/lib/relative.so")
        self.assertEqual(relative.resolved_guest_path, "/lib/libreal.so.1")
        self.assertEqual(relative.host_path, self.root / "lib/libreal.so.1")
        self.assertEqual(relative.symlink_chain, ("/lib/relative.so",))

        absolute = self.resolver.resolve("/lib/absolute.so")
        self.assertEqual(absolute.resolved_guest_path, "/usr/lib/usrreal.so.1")
        self.assertEqual(absolute.host_path, self.root / "usr/lib/usrreal.so.1")

        # Guest-absolute target is anchored at the supplied root, never host /etc.
        rootetc = self.resolver.resolve("/lib/rootetc.so")
        self.assertEqual(rootetc.host_path, self.root / "etc/passwd")
        self.assertEqual(rootetc.host_path.read_text(encoding="utf-8"), "synthetic-root")

        nested = self.resolver.resolve("/lib/subdir/usrreal.so.1")
        self.assertEqual(nested.host_path, self.root / "usr/lib/usrreal.so.1")
        self.assertEqual(nested.symlink_chain, ("/lib/subdir",))

    def test_broken_links_and_missing_interpreter(self) -> None:
        os.symlink("missing.so.1", self.root / "lib/broken.so")
        with self.assertRaises(BrokenSymlink):
            self.resolver.resolve("/lib/broken.so")
        with self.assertRaises(MissingGuestPath):
            self.resolver.resolve("/lib/not-there.so")
        with self.assertRaises(MissingGuestPath):
            self.resolver.resolve_interpreter("/lib/ld-linux.so.3")
        os.symlink("ld-armhf.so.3", self.root / "lib/ld-linux.so.3")
        with self.assertRaises(BrokenSymlink):
            self.resolver.resolve_interpreter("/lib/ld-linux.so.3")
        (self.root / "lib/ld-armhf.so.3").write_bytes(b"loader")
        resolved = self.resolver.resolve_interpreter("/lib/ld-linux.so.3")
        self.assertEqual(resolved.resolved_guest_path, "/lib/ld-armhf.so.3")

    def test_escapes_direct_and_through_symlinks_are_rejected(self) -> None:
        os.symlink("../../outside/secret", self.root / "lib/escape-relative")
        os.symlink("/../outside/secret", self.root / "lib/escape-absolute")
        os.symlink("../..", self.root / "lib/updir")
        hostile = [
            "/lib/../../outside/secret",
            "/../outside/secret",
            "/lib/escape-relative",
            "/lib/escape-absolute",
            "/lib/updir/outside/secret",
        ]
        for path in hostile:
            with self.subTest(path=path):
                with self.assertRaises(SysrootEscape):
                    self.resolver.resolve(path)
        # Nothing was read from the outside file.
        self.assertEqual((self.outside / "secret").read_text(encoding="utf-8"), "outside")

    def test_cycles_and_symlink_limits_are_rejected(self) -> None:
        os.symlink("loop-b", self.root / "lib/loop-a")
        os.symlink("loop-a", self.root / "lib/loop-b")
        os.symlink("self.so", self.root / "lib/self.so")
        with self.assertRaises(SymlinkCycle):
            self.resolver.resolve("/lib/loop-a")
        with self.assertRaises(SymlinkCycle):
            self.resolver.resolve("/lib/self.so")
        # Construct a finite chain longer than max_symlinks=2.
        resolver = SysrootResolver(self.root, max_symlinks=2)
        (self.root / "lib/target").write_bytes(b"x")
        os.symlink("target", self.root / "lib/one")
        os.symlink("one", self.root / "lib/two")
        os.symlink("two", self.root / "lib/three")
        with self.assertRaises(SymlinkCycle):
            resolver.resolve("/lib/three")

    def test_invalid_and_hostile_path_syntax(self) -> None:
        for path in (
            "",
            "lib/libreal.so.1",
            "//lib/libreal.so.1",
            "/lib//libreal.so.1",
            "/lib/./libreal.so.1",
            "/lib/libreal.so.1/",
            "/lib\\libreal.so.1",
            "/lib/\x00x",
            None,
            123,
        ):
            with self.subTest(path=path):
                with self.assertRaises(InvalidGuestPath):
                    self.resolver.resolve(path)  # type: ignore[arg-type]
        with self.assertRaises(InvalidGuestPath):
            self.resolver.lookup_provider("../libreal.so.1")
        with self.assertRaises(InvalidGuestPath):
            self.resolver.lookup_provider("libreal.so.1", ["/lib/../usr/lib"])

    def test_duplicate_providers_and_alias_identity(self) -> None:
        (self.root / "lib/libdup.so.1").write_bytes(b"first")
        (self.root / "usr/lib/libdup.so.1").write_bytes(b"second")
        lookup = self.resolver.lookup_provider("libdup.so.1")
        self.assertEqual(len(lookup.providers), 2)
        self.assertTrue(lookup.ambiguous)
        self.assertEqual(len(lookup.unique_targets), 2)
        self.assertEqual(
            [provider.guest_path for provider in lookup.providers],
            ["/lib/libdup.so.1", "/usr/lib/libdup.so.1"],
        )
        # Two names for one target are aliases, not duplicate providers.
        os.symlink("libreal.so.1", self.root / "lib/libalias.so")
        os.symlink("../../lib/libreal.so.1", self.root / "usr/lib/libalias.so")
        alias_lookup = self.resolver.lookup_provider("libalias.so")
        self.assertEqual(len(alias_lookup.providers), 2)
        self.assertFalse(alias_lookup.ambiguous)
        self.assertEqual(alias_lookup.unique_targets, (self.root / "lib/libreal.so.1",))
        self.assertEqual(
            alias_lookup.guest_paths_for(self.root / "lib/libreal.so.1"),
            ("/lib/libalias.so", "/usr/lib/libalias.so"),
        )

    def test_missing_provider_and_invalid_root(self) -> None:
        lookup = self.resolver.lookup_provider("absent.so.1")
        self.assertEqual(lookup.providers, ())
        self.assertFalse(lookup.ambiguous)
        with self.assertRaises(SysrootError):
            SysrootResolver(self.base / "missing")
        with self.assertRaises(SysrootError):
            SysrootResolver(self.root, max_symlinks=0)
        with self.assertRaises(SysrootError):
            SysrootResolver(self.root, max_symlinks=True)


if __name__ == "__main__":
    unittest.main()
