"""Independent-review regression witnesses; disposable trusted synthetic worlds."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import worldheart_v02_1 as wh


class ReviewBoundaries(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)

    def cli(self, commands, *args):
        result = subprocess.run(
            [sys.executable, str(ROOT / "worldheart_v02_1.py"), *args],
            input=commands, cwd=self.root, encoding="utf-8",
            env=dict(os.environ, TERM="dumb", PYTHONIOENCODING="utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def aliased_journals(self):
        if not all(hasattr(os, name) for name in
                   ("link", "O_NOFOLLOW", "O_NONBLOCK")):
            self.skipTest("guarded journal append or hard links unavailable")
        self.cli("17\nq\n")
        self.cli("31\nq\n", "--ordering-mode", wh.CANONICAL_ORDERING)
        legacy = self.root / wh.SAVE_DIR / wh.EVENT_FILE
        canonical = self.root / wh.CANONICAL_SAVE_DIR / wh.EVENT_FILE
        self.assertFalse(os.path.samefile(legacy.parent, canonical.parent))
        canonical.unlink()
        try:
            os.link(legacy, canonical)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("hard links unavailable: %s" % exc)
        self.assertTrue(os.path.samefile(legacy, canonical))
        self.assertGreaterEqual(legacy.stat().st_nlink, 2)
        return legacy, canonical

    def test_canonical_resume_does_not_append_to_hardlinked_legacy_journal(self):
        legacy, canonical = self.aliased_journals()
        before = legacy.read_bytes()
        result = self.cli("y\nq\n", "--ordering-mode", wh.CANONICAL_ORDERING)
        self.assertIn("Recovered transition 0", result.stdout)
        self.assertEqual(legacy.read_bytes(), before)
        self.assertEqual(canonical.read_bytes(), before)

    def test_legacy_resume_does_not_append_to_hardlinked_canonical_journal(self):
        legacy, canonical = self.aliased_journals()
        before = canonical.read_bytes()
        result = self.cli("y\nq\n")
        self.assertIn("Recovered transition 0", result.stdout)
        self.assertEqual(canonical.read_bytes(), before)
        self.assertEqual(legacy.read_bytes(), before)

    def duplicate_checkpoint(self):
        for name, value in (("SAVE_DIR", self.root / "legacy"),
                            ("CANONICAL_SAVE_DIR", self.root / "canonical")):
            p = patch.object(wh, name, str(value))
            p.start()
            self.addCleanup(p.stop)
        world = wh.World(31, ordering_mode=wh.CANONICAL_ORDERING)
        path = Path(world.save())
        original = path.read_text(encoding="utf-8")
        self.assertTrue(original.startswith("{"))
        # The valid last value hides a contradictory earlier mode under
        # Python's ordinary last-key-wins JSON parsing.
        path.write_text('{"ordering_mode":"legacy-set-v1",' + original[1:],
                        encoding="utf-8")
        return world, path

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def test_duplicate_canonical_key_refuses_before_decode(self):
        _, path = self.duplicate_checkpoint()
        before = self.snapshot()
        with patch.object(wh.pickle, "loads",
                          side_effect=AssertionError("decoded")) as decode:
            with self.assertRaises(ValueError):
                wh.World.load(path, ordering_mode=wh.CANONICAL_ORDERING)
            decode.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_duplicate_canonical_rolling_target_preserved_on_save(self):
        world, path = self.duplicate_checkpoint()
        before = self.snapshot()
        with self.assertRaises(ValueError):
            world.save(path)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
