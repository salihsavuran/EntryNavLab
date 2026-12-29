"""Compare static symbol/version predictions with isolated qemu-arm runs.

Only the original synthetic probes built by ``tools.linkage_probes`` are
executed.  Each variant gets a fresh isolated temporary library tree copied
from the read-only Debian lab sysroot; the runner never accepts arbitrary
program or library paths from callers.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tools.linkage_match import (
    LinkageProvider,
    match_requirements,
    provider_from_elf,
    requirements_from_report,
)
from tools.linkage_probes import (
    ROOT,
    build_probe_matrix,
    build_timeout_probe,
    tool_environment,
    tool_paths,
)
from tools.linkage_symbols import read_dynamic_symbols
from tools.runtime_sysroot import SysrootError, SysrootResolver

SCHEMA = "entrynav-linkage-runtime/v1"
VARIANTS = ("matching", "wrong_version", "wrong_symbol")


class LinkageRuntimeError(RuntimeError):
    """Raised when the isolated synthetic runtime experiment cannot run."""


def _copy_sysroot_files(project_root: Path) -> tuple[Path, Path]:
    sysroot = project_root / ".lab/guest/sysroot"
    try:
        resolver = SysrootResolver(sysroot)
        loader = resolver.resolve("/lib/ld-linux.so.3").host_path
        libc = resolver.resolve("/lib/arm-linux-gnueabihf/libc.so.6").host_path
    except SysrootError as exc:
        raise LinkageRuntimeError(f"lab sysroot prerequisite missing: {exc}") from exc
    if not loader.is_file() or not libc.is_file():
        raise LinkageRuntimeError("lab sysroot loader/libc missing")
    return loader, libc


def _make_isolated_tree(
    tree: Path,
    *,
    loader: Path,
    libc: Path,
    provider: Path,
    consumer: Path,
) -> None:
    (tree / "lib/arm-linux-gnueabihf").mkdir(parents=True, exist_ok=True)
    (tree / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(loader, tree / "lib/ld-linux.so.3")
    shutil.copy2(libc, tree / "lib/arm-linux-gnueabihf/libc.so.6")
    (tree / "lib/libc.so.6").symlink_to("arm-linux-gnueabihf/libc.so.6")
    shutil.copy2(provider, tree / "lib/libtarget.so.1")
    shutil.copy2(consumer, tree / "bin/consumer")


def _sanitize(text: str, *, tree: Path, work: Path) -> str:
    result = text.replace(str(tree), "<temporary-tree>")
    result = result.replace(str(work), "<temporary-work>")
    return result.strip()


def _expected_diagnostic(prediction: dict[str, Any], requirement_info: dict[str, Any]) -> dict[str, Any]:
    status = prediction["status"]
    if status == "matched":
        return {"kind": "positive_return", "returncode": 42}
    if status == "missing":
        reason = prediction.get("reason")
        if reason == "version_missing":
            return {
                "kind": "expected_failure",
                "reason": reason,
                "must_contain": [requirement_info.get("version") or ""],
                "must_not_return": [0, 42],
                "keyword_any": ["not found", "version"],
            }
        if reason == "symbol_missing":
            return {
                "kind": "expected_failure",
                "reason": reason,
                "must_contain": [requirement_info.get("symbol") or ""],
                "must_not_return": [0, 42],
                "keyword_any": ["undefined symbol", "symbol lookup error"],
            }
        return {
            "kind": "expected_failure",
            "reason": reason,
            "must_contain": [requirement_info.get("provider") or ""],
            "must_not_return": [0, 42],
            "keyword_any": ["not found", "undefined symbol", "error"],
        }
    return {
        "kind": "unexpected_prediction",
        "reason": status,
        "must_contain": [],
        "must_not_return": [0, 42],
        "keyword_any": [],
    }


def _diagnostic_matches(
    expected: dict[str, Any], observed: dict[str, Any]
) -> bool:
    if observed["timed_out"]:
        return False
    if expected["kind"] == "positive_return":
        return observed["returncode"] == expected["returncode"]
    if expected["kind"] != "expected_failure":
        return False
    if observed["returncode"] in expected.get("must_not_return", []):
        return False
    stderr = observed["stderr"]
    for token in expected.get("must_contain", []):
        if token and token not in stderr:
            return False
    keywords = expected.get("keyword_any", [])
    if keywords and not any(keyword in stderr for keyword in keywords):
        return False
    return True


def run_variant(
    variant: str,
    *,
    provider: Path,
    consumer: Path,
    loader: Path,
    libc: Path,
    work: Path,
    project_root: Path = ROOT,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Run one freshly built synthetic variant in its own temporary tree."""
    if variant not in VARIANTS:
        raise LinkageRuntimeError(f"unknown synthetic variant: {variant}")
    tree = work / "trees" / variant
    if tree.exists():
        shutil.rmtree(tree)
    _make_isolated_tree(
        tree,
        loader=loader,
        libc=libc,
        provider=provider,
        consumer=consumer,
    )
    qemu = tool_paths(project_root)["qemu_arm"]
    env = tool_environment(project_root)
    command = [
        qemu,
        "-L",
        str(tree),
        "-U",
        "LD_LIBRARY_PATH,LD_PRELOAD",
        "-E",
        "LD_LIBRARY_PATH=/lib",
        "-E",
        "LD_BIND_NOW=1",
        str(tree / "bin/consumer"),
    ]
    timed_out = False
    try:
        result = subprocess.run(
            command,
            cwd=tree,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        returncode = result.returncode
        stdout = result.stdout
        stderr = result.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = None
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    return {
        "returncode": returncode,
        "stdout": _sanitize(stdout, tree=tree, work=work),
        "stderr": _sanitize(stderr, tree=tree, work=work),
        "diagnostic": _sanitize(stderr, tree=tree, work=work).splitlines()[0]
        if stderr
        else "",
        "timed_out": timed_out,
        "isolated_tree": True,
        "immediate_binding": True,
    }


def run_timeout_experiment(
    *,
    project_root: str | Path = ROOT,
    work_directory: str | Path,
    timeout_s: float = 0.25,
) -> dict[str, Any]:
    """Run the original infinite-loop probe and assert its bounded timeout."""
    import time

    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise LinkageRuntimeError("timeout_s must be a positive number")
    root = Path(project_root)
    work = Path(work_directory)
    work.mkdir(parents=True, exist_ok=True)
    probe = build_timeout_probe(work / "timeout-build", project_root=root)
    qemu = tool_paths(root)["qemu_arm"]
    env = tool_environment(root)
    started = time.monotonic()
    timed_out = False
    returncode: int | None = None
    stdout = ""
    stderr = ""
    try:
        result = subprocess.run(
            [qemu, str(probe)],
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        returncode = result.returncode
        stdout = result.stdout
        stderr = result.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    elapsed = time.monotonic() - started
    return {
        "schema": "entrynav-linkage-timeout/v1",
        "timed_out": timed_out,
        "timeout_s": timeout_s,
        "elapsed_s": round(elapsed, 6),
        "returncode": returncode,
        "stdout": _sanitize(stdout, tree=work, work=work),
        "stderr": _sanitize(stderr, tree=work, work=work),
    }


def run_runtime_experiment(
    *,
    project_root: str | Path = ROOT,
    timeout_s: float = 10.0,
    work_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Build probes, predict statically and compare qemu-arm-static results."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise LinkageRuntimeError("timeout_s must be a positive number")
    root = Path(project_root)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if work_directory is None:
        temporary = tempfile.TemporaryDirectory(prefix="entrynav-linkage-runtime-")
        work = Path(temporary.name)
        work.mkdir(parents=True, exist_ok=True)
    else:
        work = Path(work_directory)
        work.mkdir(parents=True, exist_ok=True)
    try:
        loader, libc = _copy_sysroot_files(root)
        matrix = build_probe_matrix(work / "build", project_root=root, timeout_s=max(30.0, timeout_s))
        consumer_report = read_dynamic_symbols(matrix.consumer)
        requirements = requirements_from_report(consumer_report)
        if len(requirements) != 1:
            raise LinkageRuntimeError(
                f"expected one consumer symbol requirement, got {len(requirements)}"
            )
        requirement = requirements[0]
        requirement_info = {
            "provider": requirement.provider,
            "symbol": requirement.symbol,
            "version": requirement.version,
        }
        consumer_hash = hashlib.sha256(matrix.consumer.read_bytes()).hexdigest()
        variants: list[dict[str, Any]] = []
        for variant in VARIANTS:
            provider = provider_from_elf("libtarget.so.1", matrix.libraries[variant])
            prediction = match_requirements(requirements, [provider])
            predicted_row = prediction["results"][0]
            prediction_summary = {
                "status": predicted_row["status"],
                "reason": predicted_row["reason"],
                "matched_provider": predicted_row["matched_provider"],
                "available_symbol_versions": predicted_row["available_symbol_versions"],
            }
            expected = _expected_diagnostic(predicted_row, requirement_info)
            observed = run_variant(
                variant,
                provider=matrix.libraries[variant],
                consumer=matrix.consumer,
                loader=loader,
                libc=libc,
                work=work,
                project_root=root,
                timeout_s=timeout_s,
            )
            diagnostic_ok = _diagnostic_matches(expected, observed)
            if observed["timed_out"]:
                outcome = "timeout"
            elif predicted_row["status"] == "matched" and observed["returncode"] == 42:
                outcome = "positive_return"
            elif predicted_row["status"] == "missing" and observed["returncode"] not in (0, 42):
                outcome = "expected_failure"
            else:
                outcome = "unexpected"
            variants.append(
                {
                    "variant": variant,
                    "artifact": {
                        "provider_sha256": provider.report.sha256,
                        "consumer_sha256": consumer_hash,
                    },
                    "predicted": prediction_summary,
                    "expected_observation": expected,
                    "observed": observed,
                    "diagnostic_matches": diagnostic_ok,
                    "consistent": bool(
                        predicted_row["status"] in ("matched", "missing")
                        and diagnostic_ok
                        and (
                            (predicted_row["status"] == "matched" and observed["returncode"] == 42)
                            or (
                                predicted_row["status"] == "missing"
                                and observed["returncode"] not in (0, 42)
                            )
                        )
                    ),
                    "outcome": outcome,
                }
            )
        positive = sum(1 for row in variants if row["outcome"] == "positive_return")
        expected_failures = sum(
            1 for row in variants if row["outcome"] == "expected_failure"
        )
        timeouts = sum(1 for row in variants if row["outcome"] == "timeout")
        return {
            "schema": SCHEMA,
            "binding": "immediate (linker NOW + LD_BIND_NOW=1)",
            "isolation": "one fresh temporary library tree per variant",
            "limits": {
                "timeout_s": timeout_s,
                "variants": list(VARIANTS),
            },
            "summary": {
                "variants": len(variants),
                "consistent": sum(1 for row in variants if row["consistent"]),
                "positive_return": positive,
                "expected_failures": expected_failures,
                "timeouts": timeouts,
            },
            "variants": variants,
        }
    finally:
        if temporary is not None:
            temporary.cleanup()
