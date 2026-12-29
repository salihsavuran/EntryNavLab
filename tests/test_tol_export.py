from __future__ import annotations

import hashlib
import hmac
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

from tools.tol_export import TolFormatError, parse_tol_bytes, parse_tol_xml


def synthetic_xml(signature: str = "ab" * 32) -> str:
    return (
        '<teleservice version="2.0"><header><msg-id>20261225-0001</msg-id>'
        '<vin>WBA00000000000000</vin></header>'
        '<MsgCmd version="1.0">drives_upload</MsgCmd><MsgParam>'
        '<drives_list>'
        '<drive id="WBA000000000000002026122512000000000001">'
        '<driver>Driver A</driver><reason>Business</reason>'
        '<customer>Customer 1</customer><departure>2026-12-25 12:00:00</departure>'
        '<dest_user>Customer 1</dest_user><drive_type>Private</drive_type>'
        '<export_type>02</export_type><trips_list>'
        '<trip id="trip-1"><start_date>2026-12-25</start_date>'
        '<start_time>12:00:00</start_time><start_date_gps>2026-12-25</start_date_gps>'
        '<start_time_gps>12:00:01</start_time_gps><start_km>100</start_km>'
        '<depart_street>Main Street 1</depart_street><depart_gps>+0100000000,+0200000000</depart_gps>'
        '<dest_street>Test Avenue 2</dest_street><dest_gps>+0101000000,+0201000000</dest_gps>'
        '<arrival_time>12:30:00</arrival_time><arrival_date>2026-12-25</arrival_date>'
        '<arrival_time_gps>12:30:01</arrival_time_gps><arrival_date_gps>2026-12-25</arrival_date_gps>'
        '<arrival_km>120</arrival_km></trip>'
        '</trips_list></drive>'
        f'<signature>{signature}</signature>'
        '</drives_list>'
        '<upload_trigger>2</upload_trigger>'
        '</MsgParam></teleservice>'
    )


def encrypt_synthetic(xml: str, key_hex: str) -> bytes:
    compressed = zlib.compress(xml.encode("utf-8"), 6)
    pad_len = (-len(compressed)) % 16
    if pad_len == 0:
        pad_len = 16
    padded = compressed + bytes([0x5A]) * pad_len
    proc = subprocess.run(
        [
            "openssl", "enc", "-aes-128-cbc", "-nopad",
            "-K", key_hex, "-iv", "00" * 16,
        ],
        input=padded,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return proc.stdout


class TolExportParser(unittest.TestCase):
    def test_plaintext_synthetic(self):
        xml = synthetic_xml()
        result = parse_tol_xml(xml.encode())
        self.assertEqual(result["drive_count"], 1)
        self.assertEqual(result["trip_count"], 1)
        self.assertEqual(result["drives"][0]["driver"], "Driver A")
        self.assertEqual(result["drives"][0]["trips"][0]["start_km"], 100)
        self.assertEqual(result["upload_trigger"], 2)
        self.assertFalse(result["contains_diagnostics"])
        self.assertEqual(result["signature"], "ab" * 32)

    def test_hmac_verification_optional(self):
        xml = synthetic_xml()
        prefix = "<teleservice version=\"2.0\"><header><msg-id>20261225-0001</msg-id>"
        # Compute the HMAC over the drive region as the firmware does.
        start = xml.index("<drives_list>") + len("<drives_list>")
        end = xml.index("<signature>")
        key = bytes(range(32))
        sig = hmac.new(key, xml[start:end].encode(), hashlib.sha256).hexdigest()
        xml = synthetic_xml(sig)
        # sanity: prefix variable documents envelope outside signed region
        self.assertTrue(prefix.startswith("<teleservice"))
        result = parse_tol_xml(xml.encode(), hmac_key_hex=key.hex())
        self.assertTrue(result["signature_verified"])
        bad = synthetic_xml("00" * 32)
        with self.assertRaises(TolFormatError):
            parse_tol_xml(bad.encode(), hmac_key_hex=key.hex())

    def test_encrypted_zlib_synthetic(self):
        key = "00112233445566778899aabbccddeeff"
        xml = synthetic_xml()
        blob = encrypt_synthetic(xml, key)
        result = parse_tol_bytes(blob, key_hex=key)
        self.assertEqual(result["container"], "aes-128-cbc+zlib+xml")
        self.assertEqual(result["header"]["vin"], "WBA00000000000000")
        self.assertEqual(result["drives"][0]["trips"][0]["arrival_km"], 120)
        with self.assertRaises(TolFormatError):
            parse_tol_bytes(blob, key_hex="00" * 16)

    def test_negative_inputs(self):
        xml = synthetic_xml()
        with self.assertRaises(TolFormatError):
            parse_tol_xml(xml.replace("<teleservice", "<!DOCTYPE x><teleservice").encode())
        with self.assertRaises(TolFormatError):
            parse_tol_xml(xml.replace('version="2.0"', 'version="3.0"').encode())
        with self.assertRaises(TolFormatError):
            parse_tol_xml(xml.replace("<export_type>02</export_type>", "<export_type>2</export_type>").encode())
        with self.assertRaises(TolFormatError):
            parse_tol_xml(xml.replace("ab" * 32, "00").encode())
        with self.assertRaises(TolFormatError):
            parse_tol_bytes(b"not-xml", key_hex="00" * 16)
        with self.assertRaises(TolFormatError):
            parse_tol_bytes(b"x" * (32 * 1024 * 1024 + 1))
        with self.assertRaises(TolFormatError):
            parse_tol_xml(b"<teleservice version='2.0'>" + b" " * (8 * 1024 * 1024))
        with self.assertRaises(TolFormatError):
            parse_tol_bytes(b"\x00" * 16, key_hex="bad")

    def test_does_not_require_or_embed_firmware_key(self):
        source = Path("tools/tol_export.py").read_text()
        self.assertNotIn("DAT_00861304", source)
        self.assertNotIn("sendKDZ", source)


if __name__ == "__main__":
    unittest.main()
