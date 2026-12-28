"""Real CLI ordering-mode and storage isolation contract; synthetic saves only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "worldheart_v02_1.py"
LEGACY = "WORLDHEART_V02_DATA"
CANONICAL = "WORLDHEART_CANONICAL_V2_DATA"
LATEST = "worldheart_v02_latest.wh"
MODE = "canonical-neighbor-v2"


class OrderingCLI(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)

    def cli(self, commands, *args):
        env = dict(os.environ, TERM="dumb", PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], input=commands,
            cwd=self.root, env=env, encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_explicit_canonical_genesis_and_resume_leave_legacy_untouched(self):
        self.ok(self.cli("17\nq\n"))
        before = self.snapshot()
        self.ok(self.cli("31\nn\nfirst\nq\n", "--ordering-mode", MODE))
        self.assertTrue((self.root / CANONICAL / "first_t000000000000.wh").is_file())
        self.assertTrue((self.root / CANONICAL / "worldheart_v02_events.jsonl").is_file())
        env = json.loads((self.root / CANONICAL / LATEST).read_text(encoding="utf-8"))
        self.assertEqual(env["ordering_mode"], MODE)
        self.assertEqual(env["seed"], 31)
        self.assertNotIn("payload", env)
        recovered = self.cli("y\nq\n", "--ordering-mode", MODE)
        self.ok(recovered)
        self.assertIn("Recovered transition 0", recovered.stdout)
        after = self.snapshot()
        self.assertEqual({k: v for k, v in after.items()
                          if k.startswith(LEGACY + "/")}, before)

    def test_default_resume_never_touches_canonical(self):
        self.ok(self.cli("31\nq\n", "--ordering-mode", MODE))
        before = self.snapshot()
        self.ok(self.cli("17\nq\n"))
        recovered = self.cli("y\nq\n")
        self.ok(recovered)
        self.assertIn("Recovered transition 0", recovered.stdout)
        env = json.loads((self.root / LEGACY / LATEST).read_text(encoding="utf-8"))
        self.assertEqual(env["seed"], 17)
        self.assertEqual(set(env), {"version", "seed", "tick", "hash", "payload"})
        after = self.snapshot()
        self.assertEqual({k: v for k, v in after.items()
                          if k.startswith(CANONICAL + "/")}, before)

    def test_unknown_ordering_refuses_before_writes(self):
        result = self.cli("17\nq\n", "--ordering-mode", "unknown")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), {})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrong_mode_checkpoint_refuses_without_fallback(self):
        self.ok(self.cli("17\nq\n"))
        dest = self.root / CANONICAL
        dest.mkdir()
        (dest / LATEST).write_bytes((self.root / LEGACY / LATEST).read_bytes())
        before = self.snapshot()
        result = self.cli("y\n31\nq\n", "--ordering-mode", MODE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Recovery failed", result.stdout)
        self.assertNotIn("Genesis seed", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_canonical_declining_resume_preserves_existing_world(self):
        self.ok(self.cli("31\nq\n", "--ordering-mode", MODE))
        before = self.snapshot()
        result = self.cli("n\n42\nq\n", "--ordering-mode", MODE)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Genesis seed", result.stdout)
        self.assertEqual(self.snapshot(), before)


    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_legacy_genesis_refuses_aliased_canonical_directory_before_events(self):
        # A canonical observer journal may survive without a latest checkpoint.
        canonical = self.root / CANONICAL
        canonical.mkdir()
        journal = canonical / "worldheart_v02_events.jsonl"
        journal.write_bytes(b'{"kind":"preserved synthetic evidence"}\n')
        try:
            (self.root / LEGACY).symlink_to(canonical, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("directory symlink unavailable: %s" % exc)
        before = {p.name: p.read_bytes() for p in canonical.iterdir()}
        result = self.cli("17\nq\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in canonical.iterdir()}, before)
        self.assertNotIn("Genesis seed", result.stdout)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_canonical_genesis_refuses_aliased_legacy_directory_before_events(self):
        legacy = self.root / LEGACY
        legacy.mkdir()
        journal = legacy / "worldheart_v02_events.jsonl"
        journal.write_bytes(b'{"kind":"preserved synthetic evidence"}\n')
        try:
            (self.root / CANONICAL).symlink_to(legacy, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("directory symlink unavailable: %s" % exc)
        before = {p.name: p.read_bytes() for p in legacy.iterdir()}
        result = self.cli("17\nq\n", "--ordering-mode", MODE)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in legacy.iterdir()}, before)
        self.assertNotIn("Genesis seed", result.stdout)


    def test_canonical_missing_latest_with_orphan_recovery_evidence_refuses_genesis(self):
        # A real named checkpoint and journal can outlive a lost rolling save.
        self.ok(self.cli("31\nn\nfirst\nq\n", "--ordering-mode", MODE))
        directory = self.root / CANONICAL
        (directory / LATEST).unlink()
        before = self.snapshot()
        self.assertIn(CANONICAL + "/first_t000000000000.wh", before)
        result = self.cli("42\nq\n", "--ordering-mode", MODE)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Genesis seed", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_canonical_missing_latest_with_interrupted_save_refuses_before_events(self):
        # Simulate interruption after staging a genuine rolling envelope.
        self.ok(self.cli("31\nq\n", "--ordering-mode", MODE))
        directory = self.root / CANONICAL
        (directory / LATEST).rename(directory / (LATEST + ".tmp"))
        before = self.snapshot()
        result = self.cli("42\nq\n", "--ordering-mode", MODE)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Genesis seed", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_canonical_existing_empty_directory_allows_genesis(self):
        (self.root / CANONICAL).mkdir()
        self.ok(self.cli("31\nq\n", "--ordering-mode", MODE))
        env = json.loads((self.root / CANONICAL / LATEST).read_text(encoding="utf-8"))
        self.assertEqual(env["seed"], 31)
        self.assertEqual(env["ordering_mode"], MODE)


if __name__ == "__main__":
    unittest.main()
