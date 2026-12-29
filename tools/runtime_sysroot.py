"""Offline sysroot path and symlink resolver.

Symlink targets are resolved purely inside the supplied root.  Guest-absolute
targets are anchored at the root, relative targets are anchored at the symlink
parent, and ``..`` may never leave the root.  No file is opened or executed.
"""
from __future__ import annotations

import os
import stat
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from tools.lab_dependencies import InventoryError, validate_library_name


class SysrootError(ValueError):
    """Base class for offline sysroot resolution errors."""


class InvalidGuestPath(SysrootError):
    """The requested guest path is not a clean absolute guest path."""


class SysrootEscape(SysrootError):
    """A path or symlink target tries to leave the supplied root."""


class SymlinkCycle(SysrootError):
    """A symlink chain loops or exceeds the configured limit."""


class MissingGuestPath(SysrootError):
    """The guest path does not exist in the supplied root."""


class BrokenSymlink(SysrootError):
    """A symlink was found but its target is absent or not traversable."""


@dataclass(frozen=True)
class Resolution:
    guest_path: str
    resolved_guest_path: str
    host_path: Path
    symlink_chain: tuple[str, ...]

    @property
    def has_symlinks(self) -> bool:
        return bool(self.symlink_chain)


@dataclass(frozen=True)
class Provider:
    name: str
    guest_path: str
    host_path: Path
    resolution: Resolution


@dataclass(frozen=True)
class ProviderLookup:
    name: str
    providers: tuple[Provider, ...]

    @property
    def unique_targets(self) -> tuple[Path, ...]:
        seen: dict[Path, None] = {}
        for provider in self.providers:
            seen.setdefault(provider.host_path, None)
        return tuple(sorted(seen))

    @property
    def ambiguous(self) -> bool:
        """True when multiple distinct files claim the same requested name."""
        return len(self.unique_targets) > 1

    def guest_paths_for(self, host_path: Path) -> tuple[str, ...]:
        return tuple(
            provider.guest_path
            for provider in self.providers
            if provider.host_path == host_path
        )


def _validate_requested_guest_path(guest_path: object) -> list[str]:
    if not isinstance(guest_path, str) or not guest_path:
        raise InvalidGuestPath("guest path must be a non-empty string")
    if "\x00" in guest_path or "\\" in guest_path:
        raise InvalidGuestPath("guest path contains a forbidden character")
    if not guest_path.startswith("/") or guest_path.startswith("//"):
        raise InvalidGuestPath(f"guest path must be absolute: {guest_path!r}")
    if guest_path == "/":
        return []
    parts = guest_path[1:].split("/")
    if any(part in ("", ".") for part in parts):
        raise InvalidGuestPath(f"guest path is not normalized: {guest_path!r}")
    return parts


def _validate_search_dir(search_dir: object) -> list[str]:
    parts = _validate_requested_guest_path(search_dir)
    if any(part == ".." for part in parts):
        raise InvalidGuestPath(f"search directory is not canonical: {search_dir!r}")
    return parts


class SysrootResolver:
    def __init__(self, root: str | Path, *, max_symlinks: int = 40) -> None:
        if isinstance(max_symlinks, bool) or not isinstance(max_symlinks, int) or max_symlinks < 1:
            raise SysrootError("max_symlinks must be a positive integer")
        root_path = Path(root)
        if not root_path.is_dir():
            raise SysrootError(f"sysroot is not a directory: {root_path}")
        self.root = root_path.resolve(strict=True)
        self.max_symlinks = max_symlinks

    def resolve(self, guest_path: str) -> Resolution:
        requested = guest_path
        parts = _validate_requested_guest_path(guest_path)
        remaining: deque[str] = deque(parts)
        resolved_parts: list[str] = []
        symlink_chain: list[str] = []
        seen_links: set[tuple[tuple[str, ...], str]] = set()

        while remaining:
            part = remaining.popleft()
            if part == "..":
                if not resolved_parts:
                    raise SysrootEscape(f"guest path escapes sysroot: {requested!r}")
                resolved_parts.pop()
                continue
            if part in ("", "."):
                continue
            current_guest = "/" + "/".join([*resolved_parts, part])
            host = self.root.joinpath(*resolved_parts, part)
            try:
                info = host.lstat()
            except FileNotFoundError as exc:
                if symlink_chain:
                    raise BrokenSymlink(
                        f"symlink target missing for {requested!r} at {current_guest!r}"
                    ) from exc
                raise MissingGuestPath(f"guest path not found: {requested!r}") from exc
            except NotADirectoryError as exc:
                if symlink_chain:
                    raise BrokenSymlink(
                        f"symlink target traverses non-directory for {requested!r}: {current_guest!r}"
                    ) from exc
                raise MissingGuestPath(f"guest path not found: {requested!r}") from exc
            except OSError as exc:
                raise SysrootError(f"cannot inspect {current_guest!r}: {exc}") from exc

            if stat.S_ISLNK(info.st_mode):
                link_key = (tuple(resolved_parts), part)
                if link_key in seen_links:
                    raise SymlinkCycle(f"symlink cycle at {current_guest!r}")
                seen_links.add(link_key)
                if len(symlink_chain) >= self.max_symlinks:
                    raise SymlinkCycle(
                        f"symlink chain exceeds {self.max_symlinks} links at {current_guest!r}"
                    )
                symlink_chain.append(current_guest)
                try:
                    target = os.readlink(host)
                except OSError as exc:
                    raise SysrootError(f"cannot read symlink {current_guest!r}: {exc}") from exc
                if not target or "\x00" in target or "\\" in target:
                    raise SysrootEscape(
                        f"unsafe symlink target at {current_guest!r}: {target!r}"
                    )
                target_parts = target.split("/")
                if target.startswith("/"):
                    # Guest-absolute symlink targets are anchored at root.
                    resolved_parts = []
                    target_parts = target_parts[1:]
                expanded: list[str] = []
                for target_part in target_parts:
                    if target_part in ("", "."):
                        continue
                    if target_part == "..":
                        expanded.append("..")
                    else:
                        expanded.append(target_part)
                remaining = deque([*expanded, *remaining])
                continue

            resolved_parts.append(part)

        resolved_guest = "/" + "/".join(resolved_parts) if resolved_parts else "/"
        host_path = self.root.joinpath(*resolved_parts)
        if not host_path.is_relative_to(self.root):
            raise SysrootEscape(f"resolved path escapes sysroot: {requested!r}")
        return Resolution(
            guest_path=requested,
            resolved_guest_path=resolved_guest,
            host_path=host_path,
            symlink_chain=tuple(symlink_chain),
        )

    def resolve_interpreter(self, interpreter: str) -> Resolution:
        resolution = self.resolve(interpreter)
        if not resolution.host_path.is_file():
            raise MissingGuestPath(f"interpreter is not a regular file: {interpreter!r}")
        return resolution

    def lookup_provider(
        self,
        name: str,
        search_dirs: Iterable[str] = ("/lib", "/usr/lib"),
    ) -> ProviderLookup:
        try:
            validated_name = validate_library_name(name, "provider name")
        except InventoryError as exc:
            raise InvalidGuestPath(str(exc)) from exc
        providers: list[Provider] = []
        for raw_dir in search_dirs:
            directory_parts = _validate_search_dir(raw_dir)
            guest_path = "/" + "/".join([*directory_parts, validated_name])
            try:
                resolution = self.resolve(guest_path)
            except (MissingGuestPath, BrokenSymlink):
                continue
            if not resolution.host_path.is_file():
                continue
            providers.append(
                Provider(
                    name=validated_name,
                    guest_path=guest_path,
                    host_path=resolution.host_path,
                    resolution=resolution,
                )
            )
        return ProviderLookup(name=validated_name, providers=tuple(providers))
