#!/usr/bin/env python3
"""Offline parser for EntryNav TOL TeleServices export files.

Only synthetic or lawfully obtained research data should be supplied.  The
firmware's embedded AES/HMAC keys are intentionally not stored in this
repository; pass external keys explicitly if you are authorised to inspect a
real export.  See docs/firmware-phase3.md for the reconstructed format.
"""
from __future__ import annotations

import argparse
import binascii
import hashlib
import hmac
import json
import re
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any

MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
ALLOWED_ROOT = "teleservice"
DRIVE_TAGS = (
    "driver", "reason", "customer", "departure", "dest_user",
    "drive_type", "export_type", "trips_list",
)
TRIP_TAGS = (
    "start_date", "start_time", "start_date_gps", "start_time_gps",
    "start_km", "depart_street", "depart_gps", "dest_street", "dest_gps",
    "arrival_time", "arrival_date", "arrival_time_gps", "arrival_date_gps",
    "arrival_km",
)
EXPORT_TYPE_RE = re.compile(r"^\d{2}$")
GPS_RE = re.compile(r"^[+-]\d{1,10},[+-]\d{1,10}$")
UPLOAD_TRIGGER_RE = re.compile(r"^[0-9a-fA-F]{1,8}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class TolFormatError(ValueError):
    """Raised when an export does not match the reconstructed container/XML."""


def _decode_key(value: str, label: str, length: int = 16) -> bytes:
    try:
        raw = bytes.fromhex(value.strip())
    except ValueError as exc:
        raise TolFormatError(f"{label} must be hexadecimal") from exc
    if len(raw) != length:
        raise TolFormatError(f"{label} must be {length} bytes ({length * 2} hex chars)")
    return raw


def _openssl_decrypt_aes_cbc(ciphertext: bytes, key: bytes) -> bytes:
    if len(ciphertext) == 0 or len(ciphertext) % 16:
        raise TolFormatError("AES-CBC ciphertext length must be a non-zero multiple of 16")
    proc = subprocess.run(
        [
            "openssl", "enc", "-d", "-aes-128-cbc", "-nopad",
            "-K", key.hex(), "-iv", "00" * 16,
        ],
        input=ciphertext,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise TolFormatError("AES-CBC decryption failed or openssl is unavailable")
    return proc.stdout


def decrypt_container(ciphertext: bytes, key_hex: str) -> bytes:
    key = _decode_key(key_hex, "key")
    return _openssl_decrypt_aes_cbc(ciphertext, key)


def decompress_payload(payload: bytes, limit: int = MAX_XML_BYTES) -> tuple[bytes, int]:
    """Inflate the zlib stream and tolerate the writer's encrypted padding tail."""
    inflater = zlib.decompressobj()
    try:
        data = inflater.decompress(payload, limit + 1)
        if len(data) > limit:
            raise TolFormatError("decompressed XML exceeds size limit")
        if not inflater.eof:
            remaining = inflater.flush(limit + 1 - len(data))
            data += remaining
        if len(data) > limit:
            raise TolFormatError("decompressed XML exceeds size limit")
        if not inflater.eof:
            raise TolFormatError("zlib stream is incomplete")
    except zlib.error as exc:
        raise TolFormatError(f"invalid zlib stream: {exc}") from exc
    tail = inflater.unused_data
    # The firmware fills the final AES block (1..16 bytes) with random or zero
    # padding after the zlib end marker.  Anything larger is not this format.
    if len(tail) > 16:
        raise TolFormatError("unexpected trailing bytes after zlib stream")
    return data, len(tail)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(elem: Any, name: str, *, required: bool = True) -> str | None:
    matches = [c for c in list(elem) if _local(c.tag) == name]
    if not matches:
        if required:
            raise TolFormatError(f"missing <{name}> in <{_local(elem.tag)}>")
        return None
    if len(matches) > 1:
        raise TolFormatError(f"duplicate <{name}> in <{_local(elem.tag)}>")
    if len(list(matches[0])):
        raise TolFormatError(f"<{name}> must contain text only")
    text = matches[0].text
    if text is None:
        return ""
    return text.strip()


def _parse_trip(elem: Any) -> dict[str, Any]:
    trip_id = elem.attrib.get("id")
    if not trip_id:
        raise TolFormatError("trip is missing id attribute")
    allowed = set(TRIP_TAGS)
    unknown = [_local(c.tag) for c in list(elem) if _local(c.tag) not in allowed]
    if unknown:
        raise TolFormatError(f"unexpected trip fields: {', '.join(unknown)}")
    result: dict[str, Any] = {"id": trip_id}
    for tag in TRIP_TAGS:
        value = _child_text(elem, tag, required=True)
        if tag in ("start_km", "arrival_km"):
            try:
                result[tag] = int(value)  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise TolFormatError(f"<{tag}> must be an integer") from exc
        elif tag in ("depart_gps", "dest_gps"):
            if not GPS_RE.match(value or ""):
                raise TolFormatError(f"<{tag}> has invalid GPS format")
            result[tag] = value
        else:
            result[tag] = value
    return result


def _parse_drive(elem: Any) -> dict[str, Any]:
    drive_id = elem.attrib.get("id")
    if not drive_id:
        raise TolFormatError("drive is missing id attribute")
    allowed = set(DRIVE_TAGS)
    unknown = [_local(c.tag) for c in list(elem) if _local(c.tag) not in allowed]
    if unknown:
        raise TolFormatError(f"unexpected drive fields: {', '.join(unknown)}")
    drive: dict[str, Any] = {"id": drive_id}
    for tag in ("driver", "reason", "customer", "departure", "dest_user", "drive_type"):
        drive[tag] = _child_text(elem, tag, required=True)
    export_type = _child_text(elem, "export_type", required=True) or ""
    if not EXPORT_TYPE_RE.match(export_type):
        raise TolFormatError("<export_type> must be two decimal digits")
    drive["export_type"] = int(export_type)
    trips_elem = [c for c in list(elem) if _local(c.tag) == "trips_list"]
    if len(trips_elem) != 1:
        raise TolFormatError("drive must contain exactly one <trips_list>")
    trips: list[dict[str, Any]] = []
    for child in list(trips_elem[0]):
        if _local(child.tag) != "trip":
            raise TolFormatError("only <trip> elements are allowed in <trips_list>")
        trips.append(_parse_trip(child))
    if not trips:
        raise TolFormatError("drive must contain at least one trip")
    drive["trips"] = trips
    return drive


def parse_tol_xml(xml_bytes: bytes, *, hmac_key_hex: str | None = None) -> dict[str, Any]:
    if len(xml_bytes) > MAX_XML_BYTES:
        raise TolFormatError("XML exceeds size limit")
    try:
        text = xml_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TolFormatError("XML is not valid UTF-8") from exc
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise TolFormatError("DOCTYPE/ENTITY declarations are not allowed")
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise TolFormatError(f"invalid XML: {exc}") from exc
    if _local(root.tag) != ALLOWED_ROOT:
        raise TolFormatError("root element must be <teleservice>")
    if root.attrib.get("version") != "2.0":
        raise TolFormatError("unsupported teleservice version (expected 2.0)")
    header = [c for c in list(root) if _local(c.tag) == "header"]
    msg_cmd_list = [c for c in list(root) if _local(c.tag) == "MsgCmd"]
    param_list = [c for c in list(root) if _local(c.tag) == "MsgParam"]
    if len(header) != 1 or len(msg_cmd_list) != 1 or len(param_list) != 1:
        raise TolFormatError("teleservice must contain one header, MsgCmd and MsgParam")
    if len(list(root)) != 3:
        raise TolFormatError("unexpected top-level teleservice elements")
    msg_id = _child_text(header[0], "msg-id", required=True)
    vin = _child_text(header[0], "vin", required=True)
    msg_cmd = msg_cmd_list[0]
    if msg_cmd.text is None or not msg_cmd.text.strip():
        raise TolFormatError("<MsgCmd> must contain a command name")
    cmd_name = msg_cmd.text.strip()
    cmd_version = msg_cmd.attrib.get("version")
    if not cmd_version:
        raise TolFormatError("<MsgCmd> is missing version attribute")
    if cmd_name != "drives_upload":
        raise TolFormatError(f"unsupported MsgCmd: {cmd_name}")
    param = param_list[0]
    if len(list(param)) != 2:
        raise TolFormatError("<MsgParam> must contain drives_list and upload_trigger")
    names = [_local(c.tag) for c in list(param)]
    if names != ["drives_list", "upload_trigger"]:
        raise TolFormatError("unexpected MsgParam child order/names")
    drives_list, upload_trigger_elem = list(param)
    drives: list[dict[str, Any]] = []
    signature_elem = None
    children = list(drives_list)
    if children and _local(children[-1].tag) == "signature":
        signature_elem = children.pop()
    for child in children:
        if _local(child.tag) != "drive":
            raise TolFormatError("only <drive> elements (and trailing <signature>) are allowed in <drives_list>")
        drives.append(_parse_drive(child))
    if signature_elem is None:
        raise TolFormatError("missing <signature> in <drives_list>")
    trigger = (upload_trigger_elem.text or "").strip()
    if not UPLOAD_TRIGGER_RE.match(trigger):
        raise TolFormatError("<upload_trigger> must be hexadecimal")
    signature = (signature_elem.text or "").strip()
    if signature and not HEX64_RE.match(signature):
        raise TolFormatError("<signature> must be 64 hex characters or empty")
    warnings: list[str] = []
    if not signature:
        warnings.append("signature is empty")
    hmac_verified: bool | None = None
    if hmac_key_hex:
        if not signature:
            raise TolFormatError("cannot verify an empty signature")
        try:
            key = _decode_key(hmac_key_hex, "hmac-key", 32)
        except TolFormatError:
            # Allow shorter synthetic keys while still requiring hex.
            try:
                key = bytes.fromhex(hmac_key_hex.strip())
            except ValueError as exc:
                raise TolFormatError("hmac-key must be hexadecimal") from exc
            if not key or len(key) > 64:
                raise TolFormatError("hmac-key length is invalid")
        start = text.find("<drives_list>")
        sig_pos = text.find("<signature>")
        if start < 0 or sig_pos < 0:
            raise TolFormatError("cannot locate signed region")
        signed = text[start + len("<drives_list>"):sig_pos].encode("utf-8")
        expected = hmac.new(key, signed, hashlib.sha256).hexdigest()
        hmac_verified = hmac.compare_digest(expected.lower(), signature.lower())
        if not hmac_verified:
            raise TolFormatError("HMAC-SHA256 signature mismatch")
    categories = [
        "teleservice_envelope", "vehicle_vin", "logbook_drives",
        "driver_reason_customer_dictionaries", "trip_time_and_odometer",
        "trip_street_and_gps", "export_type_upload_trigger",
        "hmac_sha256_signature",
    ]
    return {
        "format": "entrynav-tol-export-xml",
        "schema_version": "2.0",
        "teleservice_version": root.attrib.get("version"),
        "header": {"msg_id": msg_id, "vin": vin},
        "msg_cmd": {"name": cmd_name, "version": cmd_version},
        "drives": drives,
        "drive_count": len(drives),
        "trip_count": sum(len(d["trips"]) for d in drives),
        "upload_trigger": int(trigger, 16) if re.search(r"[a-fA-F]", trigger) else int(trigger, 10),
        "upload_trigger_raw": trigger,
        "signature": signature,
        "signature_verified": hmac_verified,
        "data_categories": categories,
        "contains_diagnostics": False,
        "contains_configuration": False,
        "warnings": warnings,
    }


def parse_tol_bytes(
    data: bytes,
    *,
    key_hex: str | None = None,
    compressed: bool = True,
    hmac_key_hex: str | None = None,
) -> dict[str, Any]:
    if len(data) > MAX_INPUT_BYTES:
        raise TolFormatError("input exceeds size limit")
    if not data:
        raise TolFormatError("empty input")
    stripped = data.lstrip()
    container = "plaintext-xml"
    if stripped.startswith(b"<"):
        if key_hex:
            raise TolFormatError("--key-hex supplied but input already looks like XML")
        xml_bytes = data
    else:
        if not key_hex:
            raise TolFormatError("encrypted container requires --key-hex")
        decrypted = decrypt_container(data, key_hex)
        if compressed:
            xml_bytes, pad_len = decompress_payload(decrypted)
            container = "aes-128-cbc+zlib+xml"
            warnings_prefix = f"ignored {pad_len} encrypted padding byte(s)"
        else:
            xml_bytes = decrypted
            container = "aes-128-cbc+xml"
            warnings_prefix = "compression disabled"
    result = parse_tol_xml(xml_bytes, hmac_key_hex=hmac_key_hex)
    result["container"] = container
    if not stripped.startswith(b"<"):
        result.setdefault("warnings", []).insert(0, warnings_prefix)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse synthetic TOL TeleServices exports offline")
    parser.add_argument("file", type=Path)
    parser.add_argument("--key-hex", help="16-byte AES-128 key in hex (not embedded in this repo)")
    parser.add_argument("--hmac-key-hex", help="optional HMAC-SHA256 verification key in hex")
    parser.add_argument("--uncompressed", action="store_true", help="container was not zlib-compressed")
    parser.add_argument("--json", action="store_true", help="pretty JSON output (default behavior)")
    args = parser.parse_args(argv)
    try:
        data = args.file.read_bytes()
        result = parse_tol_bytes(
            data,
            key_hex=args.key_hex,
            compressed=not args.uncompressed,
            hmac_key_hex=args.hmac_key_hex,
        )
    except (OSError, TolFormatError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
