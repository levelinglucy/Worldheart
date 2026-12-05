"""Supplement to windows_pr10_probe.py; uses its pinned checkout and fixtures."""
import unittest
import os
from pathlib import Path
import subprocess
from unittest.mock import patch
import windows_pr10_probe as p

class WindowsFollowup(p.WindowsCheckpoint):
    # Only load the three methods named in load_tests below.
    def test_direntry_versus_stat_and_separate_flag_gate(self):
        sibling = self.data / "same-checkpoint.wh"
        os.link(self.latest, sibling)
        before = p.frozen(self.data)
        with os.scandir(self.data) as entries:
            entry = next(e for e in entries if e.name == p.LATEST)
            from_direntry = entry.stat(follow_symlinks=False)
            direct = os.stat(entry.path, follow_symlinks=False)
        self.assertEqual((from_direntry.st_dev, from_direntry.st_ino, from_direntry.st_nlink), (0, 0, 0))
        self.assertEqual(direct.st_nlink, 2)
        print("METADATA: DirEntry.stat nlink=0; os.stat(follow_symlinks=False) nlink=2")
        self.assertTrue(os.path.samefile(self.latest, sibling))
        candidate = self.root / "candidate-roots"
        candidate.mkdir()
        with self.assertRaisesRegex(OSError, "primary checkpoint is not multiply hard-linked"):
            p.copyout.prepare_offline_copy(self.data, candidate)
        self.assertEqual(list(candidate.iterdir()), [])
        dest = candidate / "separate-guard.wh"
        with self.assertRaisesRegex(OSError, "safe no-follow/nonblocking read flags unavailable"):
            p.copyout._copy_file(self.latest, dest, p.copyout._identity(direct))
        self.assertFalse(dest.exists())
        self.assertEqual(p.frozen(self.data), before)
        self.assertTrue(os.path.samefile(self.latest, sibling))
    def test_directory_junction_is_refused(self):
        junction = self.root / "junction"
        # Both sides are controlled names beneath the same temporary root.
        made = subprocess.run(["cmd.exe","/d","/c","mklink","/J","junction",p.DATA],
                cwd=self.root, capture_output=True, timeout=15)
        if made.returncode:
            self.skipTest("could not create synthetic directory junction")
        self.assertTrue(os.path.isjunction(junction))
        self.assertFalse(junction.is_symlink())
        for op in (p.wh.World.load, self.world.save):
            with self.assertRaisesRegex(OSError, "symlinked parent or ancestor"):
                op(str(junction/p.LATEST))
        self.assertEqual(p.frozen(self.data), self.before)
    def test_alias_descriptor_gate_does_not_open(self):
        # A mocked *already resolved* binding checks only gate ordering;
        # it is not a native symlink test.
        with patch.object(p.wh,"checkpoint_target",return_value=(str(self.latest), (1,2,p.LATEST,1,3))), \
             patch.object(p.wh.os, "open") as opening:
            with self.assertRaisesRegex(OSError, "no safe descriptor flags"):
                p.wh.World.load(str(self.data/"synthetic-alias.wh"))
            opening.assert_not_called()
        self.assertEqual(p.frozen(self.data), self.before)

    def test_ordinary_windows_save_does_not_append_journal(self):
        journal = self.data / p.EVENT
        self.assertFalse(journal.exists())
        legacy = b'{"tick":0,"kind":"SYNTHETIC_CONTROL","data":{}}\n'
        journal.write_bytes(legacy)
        self.world.tick = 5
        self.world.save()
        self.assertEqual(self.world.events[-1]["kind"], "CHECKPOINT")
        self.assertEqual(p.wh.World.load().tick, 5)
        self.assertEqual(journal.read_bytes(), legacy)

def load_tests(loader, suite, pattern):
    names = ("test_direntry_versus_stat_and_separate_flag_gate", "test_directory_junction_is_refused",
             "test_alias_descriptor_gate_does_not_open", "test_ordinary_windows_save_does_not_append_journal")
    return unittest.TestSuite(WindowsFollowup(n) for n in names)

if __name__ == "__main__":
    unittest.main(verbosity=2)
