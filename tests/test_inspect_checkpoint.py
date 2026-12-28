"""Read-only envelope tests using synthetic bytes; no pickle is executed."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "inspect_checkpoint.py"
spec = importlib.util.spec_from_file_location("worldheart_inspector", INSPECTOR)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def envelope(payload=b"synthetic untrusted bytes"):
    return {
        "version": "0.2.1", "seed": 7, "tick": 12,
        "payload": payload.hex(),
        "hash": hashlib.blake2b(payload, digest_size=8).hexdigest(),
    }


class InspectorTests(unittest.TestCase):
    def run_case(self, data, expected_status=0):
        with tempfile.TemporaryDirectory(prefix="worldheart-inspect-") as tmp:
            path = Path(tmp) / "example.wh"
            path.write_bytes(data)
            before = path.read_bytes()
            proc = subprocess.run([sys.executable, str(INSPECTOR), str(path)],
                                  text=True, capture_output=True, timeout=10)
            self.assertEqual(proc.returncode, expected_status, proc.stderr)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["example.wh"])
            return proc

    def test_valid_envelope_does_not_unpickle_or_decompress(self):
        result = self.run_case(json.dumps(envelope(b"not even valid compressed pickle")).encode())
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "checksum_matches")
        self.assertEqual(report["tick"], 12)
        self.assertIn("not authenticity", report["warning"])

    def test_checksum_mismatch_is_nonzero_and_preserved(self):
        item = envelope()
        item["hash"] = "0" * 16 if item["hash"] != "0" * 16 else "1" * 16
        proc = self.run_case(json.dumps(item).encode(), expected_status=1)
        self.assertEqual(json.loads(proc.stdout)["status"], "checksum_mismatch")

    def test_duplicate_and_nonstandard_json_refused(self):
        self.run_case(b'{"version":"a","version":"b"}', expected_status=2)
        item = json.dumps(envelope()).replace('"tick": 12', '"tick": NaN')
        self.run_case(item.encode(), expected_status=2)

    def test_bad_structure_and_hex_refused(self):
        self.run_case(b'[]', expected_status=2)
        item = envelope()
        item["payload"] = "zz"
        self.run_case(json.dumps(item).encode(), expected_status=2)
        item = envelope()
        item["seed"] = True
        self.run_case(json.dumps(item).encode(), expected_status=2)

    def test_size_bound_refuses_even_with_forged_size_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oversized.wh"
            path.write_bytes(b" " * (module.MAX_FILE_BYTES + 1))
            with self.assertRaisesRegex(ValueError, "16 MiB"):
                module.inspect(str(path))

    def test_symlink_and_fifo_are_not_followed(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.wh"
            real.write_text(json.dumps(envelope()))
            link = Path(tmp) / "alias.wh"
            try:
                link.symlink_to(real)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks unsupported")
            proc = subprocess.run([sys.executable, str(INSPECTOR), str(link)],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(real.read_text(), json.dumps(envelope()))
            if hasattr(os, "mkfifo"):
                fifo = Path(tmp) / "pipe.wh"
                os.mkfifo(fifo)
                proc = subprocess.run([sys.executable, str(INSPECTOR), str(fifo)],
                                      capture_output=True, text=True, timeout=10)
                self.assertEqual(proc.returncode, 2)

    def test_no_safe_open_flags_refuses_without_access(self):
        with mock.patch.object(module.os, "O_NOFOLLOW", None, create=True):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                module.inspect("must-not-open")



def canonical_envelope(payload=b"not compressed pickle"):
    item = envelope(payload)
    item["version"] = "0.2.1-rc1"
    item["format"] = "worldheart-checkpoint-v2"
    item["ordering_mode"] = "canonical-neighbor-v2"
    item["state_payload"] = item.pop("payload")
    return item


class CanonicalInspectorTests(unittest.TestCase):
    def run_reports(self, first, second=None, expected=0):
        with tempfile.TemporaryDirectory(prefix="worldheart-canonical-inspect-") as tmp:
            directory = Path(tmp)
            paths = [directory / "first.wh"]
            items = [first]
            if second is not None:
                paths.append(directory / "second.wh")
                items.append(second)
            for path, item in zip(paths, items):
                path.write_bytes(json.dumps(item).encode("utf-8"))
            before = {p.name: p.read_bytes() for p in paths}
            args = [sys.executable, str(INSPECTOR), str(paths[0])]
            if second is not None:
                args.extend(["--against", str(paths[1])])
            proc = subprocess.run(args, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)
            if expected == 2:
                self.assertEqual(proc.stdout, "")
                return None
            return json.loads(proc.stdout)

    def test_canonical_outer_checksum_without_decoding_state(self):
        item = canonical_envelope()
        report = self.run_reports(item)
        self.assertEqual(report["status"], "checksum_matches")
        self.assertEqual(report["format"], item["format"])
        self.assertEqual(report["ordering_mode"], item["ordering_mode"])
        self.assertEqual(report["payload_bytes"], len(bytes.fromhex(item["state_payload"])))
        item["hash"] = "0" * 16 if item["hash"] != "0" * 16 else "1" * 16
        self.assertEqual(self.run_reports(item, expected=1)["status"], "checksum_mismatch")

    def test_malformed_canonical_and_mixed_envelopes_refused(self):
        for key, value in (
            ("format", "unknown"), ("ordering_mode", "legacy-set-v1"),
            ("version", "future"), ("tick", True), ("state_payload", "zz"),
            ("payload", "00"), ("unknown_field", 1),
        ):
            with self.subTest(key=key):
                item = canonical_envelope()
                item[key] = value
                self.run_reports(item, expected=2)
        for key in ("format", "ordering_mode", "state_payload"):
            with self.subTest(missing=key):
                item = canonical_envelope()
                del item[key]
                self.run_reports(item, expected=2)
        legacy = envelope()
        legacy["ordering_mode"] = "canonical-neighbor-v2"
        self.run_reports(legacy, expected=2)

    def test_pair_never_ranks_across_modes(self):
        legacy = envelope()
        legacy["version"] = "0.2.1-rc1"
        canonical = canonical_envelope()
        canonical["tick"] += 5
        for first, second in ((legacy, canonical), (canonical, legacy)):
            report = self.run_reports(first, second)
            self.assertEqual(report["comparison"]["status"], "different_recorded_identity")
            self.assertIsNone(report["comparison"]["higher_recorded_tick"])
            self.assertIsNone(report["comparison"]["second_minus_first_tick"])

    def test_canonical_pair_retains_checksum_and_tick_rules(self):
        first, second = canonical_envelope(), canonical_envelope()
        second["tick"] += 5
        report = self.run_reports(first, second)["comparison"]
        self.assertEqual(report["status"], "same_recorded_identity")
        self.assertEqual(report["second_minus_first_tick"], 5)
        self.assertEqual(report["higher_recorded_tick"], "second")
        second["hash"] = "0" * 16 if second["hash"] != "0" * 16 else "1" * 16
        report = self.run_reports(first, second, expected=1)["comparison"]
        self.assertEqual(report["status"], "checksum_mismatch")
        self.assertIsNone(report["higher_recorded_tick"])
        del second["format"]
        self.run_reports(first, second, expected=2)

    def test_legacy_single_report_schema_unchanged(self):
        report = self.run_reports(envelope())
        self.assertEqual(set(report), {
            "status", "version", "seed", "tick", "file_bytes", "payload_bytes", "warning",
        })

if __name__ == "__main__":
    unittest.main()
