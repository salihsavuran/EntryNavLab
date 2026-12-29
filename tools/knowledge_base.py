#!/usr/bin/env python3
"""Validation, deduplication and Markdown table generation for knowledge/."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT_DEFAULT = Path("knowledge")
FORBIDDEN_PATTERNS = [
    (re.compile(r"/home/[A-Za-z0-9._-]+"), "private home path"),
    (re.compile(r"/tmp/opencode"), "private work path"),
    (re.compile(r"reports/private"), "private report path"),
    (re.compile(r"firmware/local"), "private firmware path"),
    (re.compile(r"/root/"), "private root path"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key material"),
    (re.compile(r"\bpassword\s*[:=]", re.I), "credential-like field"),
]
SECRET_LIKE = re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,})\b")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[Any]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number}: invalid JSON: {exc}") from exc
    return rows


def _type_ok(value: Any, expected: Any) -> bool:
    if isinstance(expected, list):
        return any(_type_ok(value, one) for one in expected)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def validate_schema(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    errors: list[str] = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return [f"{path}: expected type {schema['type']}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in enum {schema['enum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match pattern {schema['pattern']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required field {key!r}")
        props = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                errors.extend(validate_schema(item, props[key], f"{path}.{key}"))
            elif additional is False:
                errors.append(f"{path}: unexpected field {key!r}")
            elif isinstance(additional, dict):
                errors.extend(validate_schema(item, additional, f"{path}.{key}"))
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if schema.get("uniqueItems") and len(value) > 1:
            seen = set()
            for item in value:
                marker = json.dumps(item, sort_keys=True, ensure_ascii=False) if isinstance(item, (dict, list)) else item
                if marker in seen:
                    errors.append(f"{path}: duplicate array item")
                    break
                seen.add(marker)
        if "items" in schema:
            for i, item in enumerate(value):
                errors.extend(validate_schema(item, schema["items"], f"{path}[{i}]"))
    return errors


def _collect_strings(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            out.extend(_collect_strings(v))
    elif isinstance(value, list):
        for v in value:
            out.extend(_collect_strings(v))
    return out


def scan_privacy(rows: list[tuple[str, Any]]) -> list[str]:
    errors = []
    for name, value in rows:
        for text in _collect_strings(value):
            for pattern, label in FORBIDDEN_PATTERNS:
                if pattern.search(text):
                    errors.append(f"privacy: {name}: contains {label}: {pattern.pattern}")
            if SECRET_LIKE.search(text):
                errors.append(f"privacy: {name}: contains secret-like token pattern")
            if "privacy" in text and isinstance(value, dict) and value.get("privacy") == "restricted":
                errors.append(f"privacy: {name}: public knowledge file contains restricted record")
    return errors


def load_data(root: Path) -> dict[str, Any]:
    return {
        "sources": load_json(root / "sources.json"),
        "findings": load_jsonl(root / "findings.jsonl"),
        "variants": load_json(root / "hardware-variants.json"),
        "conflicts": load_json(root / "claim-conflicts.json"),
        "firmware": load_json(root / "firmware-matrix.json"),
        "dependencies": load_json(root / "dependency-matrix.json"),
        "interfaces": load_json(root / "interface-specifications.json"),
        "questions": load_json(root / "research-questions.json"),
        "acquisition": load_json(root / "hmi-acquisition-matrix.json"),
    }


def validate_all(root: Path = ROOT_DEFAULT) -> list[str]:
    errors: list[str] = []
    schemas = {p.name: load_json(p) for p in sorted((root / "schemas").glob("*.schema.json"))}
    try:
        data = load_data(root)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [f"load error: {exc}"]
    checks = [
        ("sources", "source.schema.json", True),
        ("findings", "finding.schema.json", True),
        ("variants", "hardware-variant.schema.json", True),
        ("conflicts", "conflict.schema.json", True),
        ("firmware", "firmware-matrix.schema.json", False),
        ("dependencies", "dependency-matrix.schema.json", False),
        ("interfaces", "interface-specifications.schema.json", False),
        ("questions", "research-question.schema.json", True),
        ("acquisition", "hmi-acquisition.schema.json", False),
    ]
    for key, schema_name, is_list in checks:
        schema = schemas.get(schema_name)
        if schema is None:
            errors.append(f"missing schema {schema_name}")
            continue
        if is_list:
            schema = {"type": "array", "items": schema}
        for err in validate_schema(data[key], schema, f"knowledge/{key}"):
            errors.append(err)
    # privacy scan on all public data
    errors.extend(scan_privacy([(k, v) for k, v in data.items()]))
    # ID uniqueness and cross references
    def unique(rows: list[dict], field: str, label: str) -> set[str]:
        ids = [r.get(field) for r in rows if isinstance(r, dict) and field in r]
        for id_, count in Counter(ids).items():
            if count > 1:
                errors.append(f"{label}: duplicate {field} {id_!r}")
        return set(ids)

    sources = unique(data["sources"], "id", "sources")
    findings = unique(data["findings"], "id", "findings")
    variants = unique(data["variants"], "variant_id", "variants")
    conflicts = unique(data["conflicts"], "conflict_id", "conflicts")
    questions = unique(data["questions"], "question_id", "questions")
    errors.extend(f"privacy: source {s.get('id')}: privacy must be public" for s in data["sources"] if s.get("privacy") != "public")
    for f in data["findings"]:
        for sid in f.get("sources", []):
            if sid not in sources:
                errors.append(f"findings {f.get('id')}: unknown source {sid}")
        if f.get("privacy") != "public":
            errors.append(f"findings {f.get('id')}: privacy must be public")
        vs = f.get("version_scope", {})
        if not any(vs.get(k) for k in ("platform_ids", "updates", "swfl", "software", "versions")):
            errors.append(f"findings {f.get('id')}: empty version mapping")
        for ref in list(f.get("related", [])) + list(f.get("supersedes", [])) + list(f.get("supplemented_by", [])) + [f.get("id")]:
            if ref and ref not in findings:
                errors.append(f"findings {f.get('id')}: unknown finding reference {ref}")
        if not f.get("limitations"):
            errors.append(f"findings {f.get('id')}: missing limitations")
    for v in data["variants"]:
        for sid in v.get("sources", []):
            if sid not in sources:
                errors.append(f"variants {v.get('variant_id')}: unknown source {sid}")
        for cid in v.get("conflict_ids", []):
            if cid not in conflicts:
                errors.append(f"variants {v.get('variant_id')}: unknown conflict {cid}")
    for c in data["conflicts"]:
        for pos in c.get("positions", []):
            fid = pos.get("finding_id")
            if fid not in findings:
                errors.append(f"conflicts {c.get('conflict_id')}: unknown finding {fid}")
            for sid in pos.get("source_ids", []):
                if sid not in sources:
                    errors.append(f"conflicts {c.get('conflict_id')}: unknown source {sid}")
            for vid in pos.get("variant_ids", []):
                if vid not in variants:
                    errors.append(f"conflicts {c.get('conflict_id')}: unknown variant {vid}")
    # firmware matrix checks
    fm = data["firmware"]
    update_pkgs = {}
    for u in fm.get("updates", []):
        for p in u.get("packages", []):
            update_pkgs.setdefault(u["artifact_id"], set()).add((p["id"], p["version"]))
    for tp in fm.get("target_packages", []):
        if (tp["package_id"], tp["version"]) not in update_pkgs.get(tp["update"], set()):
            errors.append(f"firmware matrix: target package {tp['package_id']} {tp['version']} absent from {tp['update']}")
        for sid in tp.get("sources", []):
            if sid not in sources:
                errors.append(f"firmware matrix: unknown source {sid}")
    for row in fm.get("swfl_catalog", []):
        if not re.match(r"^[0-9A-F]{8}$", row.get("swfl_id", "")):
            errors.append(f"firmware matrix: invalid SWFL id {row.get('swfl_id')!r}")
        for sid in row.get("sources", []):
            if sid not in sources:
                errors.append(f"firmware matrix: unknown source {sid}")
    dep_ids = unique(data["dependencies"].get("dependencies", []), "id", "dependencies")
    for row in data["dependencies"].get("dependencies", []):
        for sid in row.get("sources", []):
            if sid not in sources:
                errors.append(f"dependencies {row.get('id')}: unknown source {sid}")
    # interface checks
    iface = data["interfaces"]
    service_ids = {s["id"] for s in iface.get("services", [])}
    if len(service_ids) != len(iface.get("services", [])):
        errors.append("interfaces: duplicate service id")
    for s in iface.get("services", []):
        for sid in s.get("sources", []):
            if sid not in sources:
                errors.append(f"interfaces {s.get('id')}: unknown source {sid}")
        names = [m["name"] for m in s.get("methods", [])]
        if len(names) != len(set(names)):
            errors.append(f"interfaces {s.get('id')}: duplicate method name")
    unique(iface.get("signals", []), "id", "signals")
    for sig in iface.get("signals", []):
        if sig.get("service_id") not in service_ids:
            errors.append(f"signal {sig.get('id')}: unknown service {sig.get('service_id')}")
        for sid in sig.get("sources", []):
            if sid not in sources:
                errors.append(f"signal {sig.get('id')}: unknown source {sid}")
    unique(iface.get("state_machines", []), "id", "state_machines")
    for sm in iface.get("state_machines", []):
        for sid in sm.get("sources", []):
            if sid not in sources:
                errors.append(f"state machine {sm.get('id')}: unknown source {sid}")
    for ec in iface.get("error_codes", []):
        for sid in ec.get("sources", []):
            if sid not in sources:
                errors.append(f"error code {ec.get('name')}: unknown source {sid}")
    for i, fd in enumerate(iface.get("dependencies", [])):
        for sid in fd.get("sources", []):
            if sid not in sources:
                errors.append(f"interface dependency {i}: unknown source {sid}")
    for q in data["questions"]:
        for fid in q.get("related_findings", []):
            if fid not in findings:
                errors.append(f"question {q.get('question_id')}: unknown finding {fid}")
        for cid in q.get("related_conflicts", []):
            if cid not in conflicts:
                errors.append(f"question {q.get('question_id')}: unknown conflict {cid}")
    frame = data["acquisition"]
    unique(frame.get("items", []), "id", "acquisition")
    for item in frame.get("items", []):
        for sid in item.get("sources", []):
            if sid not in sources:
                errors.append(f"acquisition {item.get('id')}: unknown source {sid}")
    return errors


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def dedupe_report(root: Path = ROOT_DEFAULT) -> dict[str, Any]:
    data = load_data(root)
    findings = data["findings"]
    by_claim: dict[str, list[str]] = {}
    by_title: dict[str, list[str]] = {}
    for f in findings:
        by_claim.setdefault(_norm(f.get("claim", "")), []).append(f["id"])
        by_title.setdefault(_norm(f.get("title", "")), []).append(f["id"])
    duplicate_findings = []
    for key, ids in by_claim.items():
        if len(ids) > 1:
            duplicate_findings.append({"kind": "claim", "ids": ids, "normalized": key})
    for key, ids in by_title.items():
        if len(ids) > 1:
            duplicate_findings.append({"kind": "title", "ids": ids, "normalized": key})
    sources = data["sources"]
    by_src: dict[str, list[str]] = {}
    for s in sources:
        key = _norm(s.get("url") or s.get("title", ""))
        by_src.setdefault(key, []).append(s["id"])
    duplicate_sources = [{"kind": "url", "ids": ids} for ids in by_src.values() if len(ids) > 1]
    questions = data["questions"]
    by_q: dict[str, list[str]] = {}
    for q in questions:
        by_q.setdefault(_norm(q.get("question", "")), []).append(q["question_id"])
    duplicate_questions = [{"kind": "question", "ids": ids} for ids in by_q.values() if len(ids) > 1]
    return {
        "duplicate_findings": duplicate_findings,
        "duplicate_sources": duplicate_sources,
        "duplicate_questions": duplicate_questions,
        "ok": not (duplicate_findings or duplicate_sources or duplicate_questions),
    }


def _esc(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _scope_text(f: dict[str, Any]) -> str:
    vs = f.get("version_scope", {})
    parts = []
    if vs.get("platform_ids"):
        parts.append("platforms=" + ",".join(vs["platform_ids"]))
    if vs.get("updates"):
        parts.append("updates=" + ",".join(vs["updates"]))
    if vs.get("swfl"):
        parts.append("swfl=" + ",".join(vs["swfl"]))
    if vs.get("software"):
        parts.append("software=" + ",".join(vs["software"]))
    if vs.get("versions"):
        parts.append("versions=" + ",".join(vs["versions"]))
    return f"[{vs.get('scope','?')}] " + "; ".join(parts)


def generate_tables(root: Path = ROOT_DEFAULT) -> str:
    data = load_data(root)
    out: list[str] = []
    out.append("# Automatisch generierte Wissensbasis-Tabellen")
    out.append("")
    out.append("Nicht manuell bearbeiten; erzeugt mit `python tools/knowledge_base.py tables` aus den JSON-Dateien unter `knowledge/`.")
    out.append("")
    out.append("## Findings")
    out.append("")
    out.append("| ID | Evidence | Area | Title | Version/Scope | Claim | Sources | Limitations |")
    out.append("|---|---|---|---|---|---|---|---|")
    for f in data["findings"]:
        out.append("| " + " | ".join(_esc(x) for x in [
            f["id"], f["evidence"], f["area"], f["title"], _scope_text(f), f["claim"],
            ", ".join(f["sources"]), " ".join(f"({i+1}) {x}" for i, x in enumerate(f["limitations"]))]) + " |")
    out.append("")
    out.append("## Hardware-Varianten")
    out.append("")
    out.append("| Variant-ID | Vehicle/Head Unit | HWEL / SWFL | Evidence | Hardware claims | Conflicts |")
    out.append("|---|---|---|---|---|---|")
    for v in data["variants"]:
        ids = v.get("identifiers", {})
        idtext = "; ".join(f"{k}={','.join(val)}" for k, val in ids.items() if val)
        hc = v.get("hardware_claims", {})
        hctext = "; ".join(f"{k}={val}" for k, val in hc.items() if val)
        out.append("| " + " | ".join(_esc(x) for x in [v["variant_id"], f"{v.get('vehicle_family','')} / {v['head_unit']}", idtext, v["evidence_class"], hctext, ", ".join(v.get("conflict_ids", []))]) + " |")
    out.append("")
    out.append("## Firmware-Matrix: Updates")
    out.append("")
    out.append("| Update | Size | SHA-256 | SWIP | Packages | Payload entries | ELF entries |")
    out.append("|---|---:|---|---|---:|---:|---:|")
    for u in data["firmware"]["updates"]:
        sw = u.get("swip", {})
        out.append("| " + " | ".join(_esc(x) for x in [u["artifact_id"], u["size"], u["sha256"], f"{sw.get('id','')} {sw.get('version','')} ({sw.get('release_status','')})", len(u.get("packages", [])), u.get("summary", {}).get("payload_file_entries", ""), u.get("summary", {}).get("elf_entries", "")]) + " |")
    out.append("")
    out.append("### Zielpakete")
    out.append("")
    out.append("| Update | Package | Version | Subsystem | File | Role | Evidence |")
    out.append("|---|---|---|---|---|---|---|")
    for p in data["firmware"]["target_packages"]:
        out.append("| " + " | ".join(_esc(x) for x in [p["update"], p["package_id"], p["version"], p.get("subsystem", ""), p["file"], p["role"], p["evidence"]]) + " |")
    out.append("")
    out.append("### SWFL-/HMI-Katalog")
    out.append("")
    out.append("| SWFL | Version | Role | Labels | Evidence | Sources | Limitations |")
    out.append("|---|---|---|---|---|---|---|")
    for s in data["firmware"]["swfl_catalog"]:
        out.append("| " + " | ".join(_esc(x) for x in [s["swfl_id"], s["version"], s["role"], ", ".join(s.get("labels", [])), s["evidence"], ", ".join(s["sources"]), "; ".join(s["limitations"])]) + " |")
    out.append("")
    out.append("## Abhängigkeitsmatrix")
    out.append("")
    out.append("| ID | Component | Kind | Present in updates | Provider | Needed by | Evidence | Expected paths |")
    out.append("|---|---|---|---|---|---|---|---|")
    for d in data["dependencies"]["dependencies"]:
        out.append("| " + " | ".join(_esc(x) for x in [d["id"], d["component"], d["kind"], "yes" if d["present_in_update_corpus"] else "no", d["provider_status"], ", ".join(d["needed_by"]), d["evidence"], "; ".join(d["expected_paths"])]) + " |")
    out.append("")
    out.append("## Schnittstellen: D-Bus-Dienste")
    out.append("")
    out.append("| ID | Bus | Service | Object path | Interface | Methods | Evidence | Notes |")
    out.append("|---|---|---|---|---|---|---|---|")
    for s in data["interfaces"]["services"]:
        methods = "; ".join(f"{m['name']}({','.join(a['type'] for a in m.get('in', []))})->({','.join(a['type'] for a in m.get('out', []))})" for m in s.get("methods", []))
        out.append("| " + " | ".join(_esc(x) for x in [s["id"], s["bus"], s["service"], s["object_path"], s["interface"], methods, s["evidence"], s.get("signature_note", "")]) + " |")
    out.append("")
    out.append("### Signale")
    out.append("")
    out.append("| ID | Service | Signal | Internal name | Args | Evidence | Notes |")
    out.append("|---|---|---|---|---|---|---|")
    for sig in data["interfaces"]["signals"]:
        args = "; ".join(f"{a.get('name','?')}:{a.get('type','?')}" for a in sig.get("args", []))
        out.append("| " + " | ".join(_esc(x) for x in [sig["id"], sig["service_id"], sig["name"], sig.get("internal_name", ""), args, sig["evidence"], sig.get("notes", "")]) + " |")
    out.append("")
    out.append("### Zustandsmaschinen und Statuscodes")
    out.append("")
    out.append("| Machine | States | Transitions | Evidence | Notes |")
    out.append("|---|---|---|---|---|")
    for sm in data["interfaces"]["state_machines"]:
        trans = "; ".join(f"{t.get('from')}->{t.get('to')}: {t.get('event')}" for t in sm.get("transitions", []))
        out.append("| " + " | ".join(_esc(x) for x in [sm["id"], ", ".join(sm["states"]), trans, sm["evidence"], sm.get("notes", "")]) + " |")
    out.append("")
    out.append("| Name | Value | Scope | Meaning | Evidence |")
    out.append("|---|---:|---|---|---|")
    for ec in data["interfaces"]["error_codes"]:
        out.append("| " + " | ".join(_esc(x) for x in [ec["name"], ec["value"], ec["scope"], ec.get("meaning", ""), ec["evidence"]]) + " |")
    out.append("")
    out.append("## Konflikte")
    out.append("")
    out.append("| ID | Topic | Positions | Status | Discriminating evidence |")
    out.append("|---|---|---|---|---|")
    for c in data["conflicts"]:
        positions = " || ".join(f"{p.get('finding_id')}: {p.get('claim')} ({p.get('evidence')})" for p in c.get("positions", []))
        out.append("| " + " | ".join(_esc(x) for x in [c["conflict_id"], c["topic"], positions, c["status"], c["discriminating_evidence"]]) + " |")
    out.append("")
    out.append("## Forschungsfragen")
    out.append("")
    out.append("| ID | Prio | Status | Question | Needed evidence | Related |")
    out.append("|---|---:|---|---|---|---|")
    for q in data["questions"]:
        out.append("| " + " | ".join(_esc(x) for x in [q["question_id"], q["priority"], q["status"], q["question"], q["needed_evidence"], ", ".join(q.get("related_findings", []) + q.get("related_conflicts", []))]) + " |")
    out.append("")
    out.append("## HMI-/Runtime-Beschaffungsmatrix")
    out.append("")
    out.append("| ID | Prio | Component | Compatibility | Availability | Legal prerequisites | Uncertainties | Evidence | Sources |")
    out.append("|---|---:|---|---|---|---|---|---|---|")
    for a in data["acquisition"]["items"]:
        out.append("| " + " | ".join(_esc(x) for x in [a["id"], a["priority"], a["component"], a["compatibility"], a["availability"], " ".join(a["legal_prerequisites"]), "; ".join(a["uncertainties"]), a["evidence"], ", ".join(a["sources"])]) + " |")
    out.append("")
    out.append("## Quellen")
    out.append("")
    out.append("| ID | Type | Title | Version | URL/Artifact | Notes |")
    out.append("|---|---|---|---|---|---|")
    for s in data["sources"]:
        out.append("| " + " | ".join(_esc(x) for x in [s["id"], s["type"], s["title"], s["version"], s.get("url", s.get("artifact_id", "")), s.get("notes", "")]) + " |")
    out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EntryNavLab knowledge base validation and table generation")
    parser.add_argument("command", choices=["validate", "tables", "dedupe"])
    parser.add_argument("--root", type=Path, default=ROOT_DEFAULT)
    parser.add_argument("--check", action="store_true", help="for tables: fail if knowledge/tables.md differs")
    parser.add_argument("--fail-on-duplicates", action="store_true", help="for dedupe: exit 1 when duplicates exist")
    args = parser.parse_args(argv)
    if args.command == "validate":
        errors = validate_all(args.root)
        if errors:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            print(f"validation failed: {len(errors)} error(s)", file=sys.stderr)
            return 1
        data = load_data(args.root)
        print(f"valid: {len(data['findings'])} findings, {len(data['sources'])} sources, "
              f"{len(data['variants'])} variants, {len(data['conflicts'])} conflicts, "
              f"{len(data['interfaces']['services'])} services, {len(data['questions'])} questions")
        return 0
    if args.command == "tables":
        content = generate_tables(args.root)
        target = args.root / "tables.md"
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                print(f"ERROR: {target} is out of date; run tools/knowledge_base.py tables", file=sys.stderr)
                return 1
            print("tables up to date")
            return 0
        target.write_text(content, encoding="utf-8")
        print(f"wrote {target} ({len(content)} bytes)")
        return 0
    if args.command == "dedupe":
        report = dedupe_report(args.root)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if args.fail_on_duplicates and not report["ok"]:
            return 1
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
