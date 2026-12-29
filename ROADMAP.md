# Acceptance ledger

- M0 — Core local workflow passed. Container validation outstanding.
- M1 — Partial. Six revisions reviewed. Extend subsystem and hardware evidence.
- M2 — Partial update analyzed. Require HWEL mapping and a compatible runtime.
- M3 — Synthetic Linux boot, dynamic glibc and controller replay passed. See [guest](docs/guest.md).
- M4 — Vehicle model and guest service stubs tested. Vendor protocols remain unverified.
- M5 — Blocked on original HMI, display and runtime evidence.
- M6 — Host demo works. Guest integration and isolation open.
- M7 — MIT selected for original code. Full CI coverage, distribution review and screenshots remain open.

Keep findings reproducible with synthetic inputs.

## 2026-12-29 integration

M3–M4 now include synthetic scenario replay, ARM linkage checks, Mesa
software rendering and host-side video composition. M5 remains open.
Next compare a guest-generated frame with the four reference layouts,
recording actual pitch, orientation and channel order. Require a verified
runtime and authorization before any original HMI experiments.
