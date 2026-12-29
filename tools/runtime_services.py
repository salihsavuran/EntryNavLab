"""Display and service prerequisite model from public sanitized notes.

This is a local scheduling/readiness model only.  It does not start systemd,
connect to D-Bus, open a display, or implement BMW/vMOST protocols.
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Mapping


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    category: str
    requires: tuple[str, ...] = ()
    wants: tuple[str, ...] = ()
    after: tuple[str, ...] = ()
    before: tuple[str, ...] = ()
    public_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        for key in ("requires", "wants", "after", "before"):
            result[key] = list(result[key])
        return result


# Names and relationships transcribed from the sanitized F48 compatibility notes
# (runtime-compatibility.md).  No protocol payloads or undocumented BMW services
# are modeled.
PUBLIC_SERVICES: dict[str, ServiceSpec] = {
    "dbus.service": ServiceSpec(
        name="dbus.service",
        category="D-Bus",
        public_note="Required/followed by LayerManager and videoserver services.",
    ),
    "X.service": ServiceSpec(
        name="X.service",
        category="X11/XCB",
        public_note="Wanted and followed by LayerManager.service.",
    ),
    "dlt.service": ServiceSpec(
        name="dlt.service",
        category="support",
        public_note="Wanted and followed by vmostd.service (logging support).",
    ),
    "LayerManager.service": ServiceSpec(
        name="LayerManager.service",
        category="LayerManager",
        requires=("dbus.service",),
        wants=("X.service",),
        after=("dbus.service", "X.service"),
        public_note="References /etc/lmparameters.par; requires dbus, wants/follows X.service.",
    ),
    "vmostd.socket": ServiceSpec(
        name="vmostd.socket",
        category="vMOST",
        public_note="Required by vmostd.service and HMI.service.",
    ),
    "vmostd.service": ServiceSpec(
        name="vmostd.service",
        category="vMOST",
        requires=("vmostd.socket",),
        wants=("dlt.service",),
        after=("vmostd.socket", "dlt.service"),
        public_note="Requires vmostd.socket; wants/follows dlt.service.",
    ),
    "videoserver.service": ServiceSpec(
        name="videoserver.service",
        category="vMOST",
        requires=("vmostd.service", "dbus.service"),
        after=("vmostd.service", "dbus.service"),
        public_note="Requires/follows vmostd.service and dbus.service.",
    ),
    "HMI.service": ServiceSpec(
        name="HMI.service",
        category="HMI",
        requires=("LayerManager.service", "vmostd.socket"),
        wants=("videoserver.service",),
        after=("LayerManager.service", "vmostd.service", "videoserver.service"),
        before=("multi-user.target",),
        public_note=(
            "Type=simple, DISPLAY=:0.0, requires LayerManager.service and "
            "vmostd.socket, wants videoserver.service, after LayerManager/"
            "vmostd/videoserver, before multi-user.target; no explicit "
            "LD_LIBRARY_PATH or WAYLAND_DISPLAY in the unit."
        ),
    ),
}


# Separated prerequisite groups from public notes.  EGL/GLES2 has no systemd
# unit in the notes; its libraries are direct HmiMain3D/libwal2d dependencies.
COMPONENT_GROUPS: dict[str, dict[str, Any]] = {
    "X11/XCB": {
        "services": ["X.service"],
        "libraries": [
            "libX11.so.6",
            "libXau.so.6",
            "libXdmcp.so.6",
            "libXext.so.6",
            "libxcb.so.1",
        ],
        "notes": "HmiMain3D directly needs X11/XCB; LayerManager wants/follows X.service.",
    },
    "EGL/GLES2": {
        "services": [],
        "libraries": ["libEGL.so", "libGLESv2.so", "libwal2d.so"],
        "notes": "No systemd service declaration in public notes; direct HMI/libwal2d libraries.",
    },
    "LayerManager": {
        "services": ["LayerManager.service"],
        "libraries": [],
        "notes": "Requires dbus.service, wants/follows X.service, references /etc/lmparameters.par.",
    },
    "vMOST": {
        "services": ["vmostd.socket", "vmostd.service", "videoserver.service"],
        "libraries": ["libvmost.so.1", "libvmostclient.so.1"],
        "notes": "Only public unit relationships are modeled; no vMOST protocol is guessed.",
    },
    "D-Bus": {
        "services": ["dbus.service"],
        "libraries": ["libdbus-1.so.3", "libdbus-glib-1.so.2"],
        "notes": "Required/followed by LayerManager and videoserver services.",
    },
    "support": {
        "services": ["dlt.service"],
        "libraries": ["libdlt.so.2"],
        "notes": "Logging support referenced by vmostd.service.",
    },
    "HMI": {
        "services": ["HMI.service"],
        "libraries": [],
        "notes": "Consumer unit; requires/follows display and vMOST prerequisites as listed.",
    },
}


class ServicePlanError(RuntimeError):
    """Base class for local readiness planning failures."""


class MissingService(ServicePlanError):
    def __init__(self, missing: str, required_by: str) -> None:
        super().__init__(f"required service {missing!r} is missing (needed by {required_by!r})")
        self.missing = missing
        self.required_by = required_by


class ServiceCycle(ServicePlanError):
    pass


class ServiceTimeout(ServicePlanError):
    def __init__(self, service: str, timeout_ms: int) -> None:
        super().__init__(f"service {service!r} not ready within {timeout_ms} ms")
        self.service = service
        self.timeout_ms = timeout_ms


class ServiceFailed(ServicePlanError):
    def __init__(self, service: str) -> None:
        super().__init__(f"service {service!r} failed to become ready")
        self.service = service


@dataclass(frozen=True)
class StartupPlan:
    target: str
    order: tuple[str, ...]
    required_services: tuple[str, ...]
    optional_services: tuple[str, ...]
    skipped_missing_optional: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        for key in ("order", "required_services", "optional_services", "skipped_missing_optional"):
            result[key] = list(result[key])
        return result


def _candidate_service_map(
    services: Mapping[str, ServiceSpec] | None,
) -> Mapping[str, ServiceSpec]:
    return PUBLIC_SERVICES if services is None else services


def _validate_service_edges(model: Mapping[str, ServiceSpec]) -> None:
    for name, spec in model.items():
        if name != spec.name:
            raise ValueError(f"service key/name mismatch: {name!r} != {spec.name!r}")
        for field in ("requires", "wants", "after", "before"):
            for reference in getattr(spec, field):
                if not isinstance(reference, str) or not reference:
                    raise ValueError(f"invalid {field} reference on {name!r}")
        for reference in (*spec.requires, *spec.wants):
            if reference not in model:
                raise ValueError(f"unknown service reference {reference!r} on {name!r}")
        for reference in spec.after:
            if reference not in model:
                raise ValueError(f"unknown after reference {reference!r} on {name!r}")


def build_readiness_plan(
    target: str = "HMI.service",
    *,
    services: Mapping[str, ServiceSpec] | None = None,
    installed: Iterable[str] | None = None,
) -> StartupPlan:
    """Resolve hard/soft prerequisites and return a deterministic start order.

    Required missing services raise ``MissingService``.  Wants are soft: a
    missing/unsatisfiable want is recorded in ``skipped_missing_optional`` and
    does not block the target.  Ordering follows explicit ``after`` edges plus
    prerequisite-before-dependent edges for scheduled requires/wants.
    """
    model = _candidate_service_map(services)
    _validate_service_edges(model)
    available = set(model) if installed is None else set(installed)
    if target not in model:
        raise ValueError(f"unknown target service: {target!r}")
    if target not in available:
        raise MissingService(target, "startup target")

    hard: set[str] = set()
    optional: set[str] = set()
    skipped_optional: set[str] = set()
    hard_visited: set[str] = set()
    soft_visited: set[str] = set()

    def visit(name: str, required_by: str, *, mandatory: bool) -> None:
        if name not in model:
            raise ValueError(f"unknown service reference {name!r}")
        if name not in available:
            if mandatory:
                raise MissingService(name, required_by)
            skipped_optional.add(name)
            return
        if mandatory:
            hard.add(name)
            optional.discard(name)
            if name in hard_visited:
                return
            hard_visited.add(name)
        else:
            if name not in hard:
                optional.add(name)
            if name in soft_visited:
                return
            soft_visited.add(name)
        spec = model[name]
        for dependency in spec.requires:
            visit(dependency, name, mandatory=mandatory)
        for dependency in spec.wants:
            visit(dependency, name, mandatory=False)

    visit(target, "startup target", mandatory=True)
    scheduled = hard | optional

    # Build explicit order edges between scheduled services.  A wanted service
    # is included only when it is present in the available set.
    edges: dict[str, set[str]] = {name: set() for name in scheduled}
    for name in scheduled:
        spec = model[name]
        for dependency in (*spec.requires, *spec.wants):
            if dependency in scheduled:
                edges[name].add(dependency)  # dependency before name
        for dependency in spec.after:
            if dependency in scheduled:
                edges[name].add(dependency)
        for successor in spec.before:
            if successor in scheduled:
                edges[successor].add(name)

    indegree = {name: 0 for name in scheduled}
    reverse: dict[str, set[str]] = {name: set() for name in scheduled}
    for name, dependencies in edges.items():
        indegree[name] = len(dependencies)
        for dependency in dependencies:
            reverse[dependency].add(name)
    ready = sorted(name for name, degree in indegree.items() if degree == 0)
    order: list[str] = []
    while ready:
        name = ready.pop(0)
        order.append(name)
        for successor in sorted(reverse[name]):
            indegree[successor] -= 1
            if indegree[successor] == 0:
                ready.append(successor)
        ready.sort()
    if len(order) != len(scheduled):
        raise ServiceCycle("service ordering cycle detected")

    # Preserve target as part of required closure; optional set consists of
    # services reachable only through soft wants.
    optional_only = optional - hard
    return StartupPlan(
        target=target,
        order=tuple(order),
        required_services=tuple(sorted(hard)),
        optional_services=tuple(sorted(optional_only)),
        skipped_missing_optional=tuple(sorted(skipped_optional)),
    )


def describe_model() -> dict[str, Any]:
    _validate_service_edges(PUBLIC_SERVICES)
    return {
        "scope": "Public sanitized service/library prerequisites only; no systemd, D-Bus, display or BMW protocol is connected.",
        "services": {
            name: PUBLIC_SERVICES[name].to_dict() for name in sorted(PUBLIC_SERVICES)
        },
        "component_groups": {
            name: {
                "services": list(group["services"]),
                "libraries": list(group["libraries"]),
                "notes": group["notes"],
            }
            for name, group in COMPONENT_GROUPS.items()
        },
    }


class FakeClock:
    def __init__(self) -> None:
        self.now_ms = 0

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta_ms: int) -> None:
        if delta_ms < 0:
            raise ValueError("clock cannot move backwards")
        self.now_ms += delta_ms


@dataclass
class FakeBehavior:
    ready_after_ms: int = 0
    fail: bool = False


class FakeServiceRuntime:
    """Local fake service manager using an injected clock and no sleeps."""

    def __init__(
        self,
        plan: StartupPlan,
        *,
        clock: FakeClock | None = None,
        behaviors: Mapping[str, FakeBehavior] | None = None,
        services: Mapping[str, ServiceSpec] | None = None,
        tick_ms: int = 100,
    ) -> None:
        self.plan = plan
        self.clock = clock or FakeClock()
        self.behaviors = dict(behaviors or {})
        self.services = PUBLIC_SERVICES if services is None else services
        self.tick_ms = tick_ms
        self.started_order: list[str] = []
        self.ready_order: list[str] = []
        self.failed_optional: list[str] = []
        self._started_at: dict[str, int] = {}
        self._ready: set[str] = set()
        self._failed: set[str] = set()

    def _behavior(self, service: str) -> FakeBehavior:
        return self.behaviors.get(service, FakeBehavior())

    def start(self, service: str) -> None:
        self.started_order.append(service)
        self._started_at[service] = self.clock.now_ms

    def wait_ready(self, service: str, timeout_ms: int) -> int:
        started = self._started_at[service]
        behavior = self._behavior(service)
        while True:
            elapsed = self.clock.now_ms - started
            if behavior.fail:
                raise ServiceFailed(service)
            if elapsed >= behavior.ready_after_ms:
                self._ready.add(service)
                if service not in self.ready_order:
                    self.ready_order.append(service)
                return self.clock.now_ms
            if elapsed >= timeout_ms:
                raise ServiceTimeout(service, timeout_ms)
            step = min(self.tick_ms, behavior.ready_after_ms - elapsed, timeout_ms - elapsed)
            self.clock.advance(max(1, step))

    def bring_up(self, timeout_ms: int = 1000) -> dict[str, Any]:
        hard = set(self.plan.required_services)
        for service in self.plan.order:
            spec = self.services.get(service)
            if spec is not None and any(
                dependency in self._failed for dependency in spec.requires
            ):
                if service in hard:
                    self._failed.add(service)
                    raise ServiceFailed(service)
                self._failed.add(service)
                self.failed_optional.append(service)
                continue
            self.start(service)
            try:
                self.wait_ready(service, timeout_ms)
            except (ServiceTimeout, ServiceFailed):
                self._failed.add(service)
                if service in hard:
                    raise
                self.failed_optional.append(service)
        return {
            "target": self.plan.target,
            "ready": self.plan.target in self._ready,
            "started_order": list(self.started_order),
            "ready_order": list(self.ready_order),
            "failed_optional": list(self.failed_optional),
            "elapsed_ms": self.clock.now_ms,
        }


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--help"]:
        print("Usage: python3 -m tools.runtime_services [--model]")
        return 0
    if arguments not in ([], ["--model"]):
        print("error: unsupported arguments", file=sys.stderr)
        return 2
    print(json.dumps(describe_model(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
