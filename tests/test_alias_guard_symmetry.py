"""Capability symmetry for explicit rolling checkpoint aliases.

Synthetic worlds and disposable directories only. Missing flags are injected
individually and together. The resolver stub covers machines that cannot
create symlinks; the real-link control covers stationary symlinks when allowed.
Neither fixture certifies concurrent path changes or power-loss durability.
"""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "worldheart_alias_guard_symmetry", str(ROOT / "worldheart_v02_1.py")
)
spec = importlib.util.spec_from_loader(loader.name, loader)
worldheart = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = worldheart
loader.exec_module(worldheart)

GUARD_CASES = (
    ("O_NOFOLLOW",),
    ("O_NONBLOCK",),
    ("O_NOFOLLOW", "O_NONBLOCK"),
)


@contextmanager
def missing_flags(*names):
    original = worldheart.os

    class WithoutFlags:
        def __getattr__(self, name):
            if name in names:
                raise AttributeError(name)
            return getattr(original, name)

    # Do not alter the process-wide os module: tempfile/shutil and Windows
    # already-missing attributes must remain unaffected by this fixture.
    with mock.patch.object(worldheart, "os", WithoutFlags()):
        yield


class AliasGuardSymmetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="worldheart-guard-symmetry-")
        previous = os.getcwd()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.chdir, previous)
        os.chdir(self.tmp.name)
        self.target = str(Path("target.wh").absolute())
        self.alias = str(Path("alias.wh").absolute())
        self.world = worldheart.World(seed=55301)
        self.world.save(self.target)

    def assert_missing_flags_refusal(self):
        for names in GUARD_CASES:
            with self.subTest(missing=names):
                before = Path(self.target).read_bytes()
                events = list(self.world.events)
                self.world.tick += 1
                with missing_flags(*names):
                    with self.assertRaisesRegex(OSError, "no safe descriptor flags"):
                        worldheart.World.load(self.alias)
                    with self.assertRaisesRegex(OSError, "no safe descriptor flags"):
                        self.world.save(self.alias)
                    self.assertEqual(worldheart.World.load(self.target).tick, 0)
                self.assertEqual(Path(self.target).read_bytes(), before)
                self.assertEqual(list(self.world.events), events)
                self.assertFalse(os.path.lexists(self.alias + ".tmp"))
                self.assertFalse(os.path.lexists(self.target + ".tmp"))

    def test_missing_flags_refusal_without_symlink_privilege(self):
        original = worldheart.checkpoint_target
        info = os.stat(self.target)
        binding = (0, 0, "target.wh", info.st_dev, info.st_ino)

        def resolve(filename):
            if filename == self.alias:
                return self.target, binding
            return original(filename)

        with mock.patch.object(worldheart, "checkpoint_target", side_effect=resolve):
            self.assert_missing_flags_refusal()

    def test_already_missing_flags_remain_missing(self):
        with missing_flags(*GUARD_CASES[-1]):
            outer = worldheart.os
            self.test_missing_flags_refusal_without_symlink_privilege()
            self.assertIs(worldheart.os, outer)
            self.assertFalse(hasattr(worldheart.os, "O_NOFOLLOW"))
            self.assertFalse(hasattr(worldheart.os, "O_NONBLOCK"))
        self.assertIs(worldheart.os, os)

    def create_alias(self):
        try:
            os.symlink("target.wh", self.alias)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("symlinks unavailable: %s" % exc)

    def test_real_alias_missing_flags(self):
        self.create_alias()
        self.assert_missing_flags_refusal()
        self.assertTrue(os.path.islink(self.alias))
        self.assertEqual(os.readlink(self.alias), "target.wh")

    def test_direct_roundtrip_without_flags(self):
        for names in GUARD_CASES:
            with self.subTest(missing=names), missing_flags(*names):
                self.world.tick += 1
                self.world.save(self.target)
                self.assertEqual(worldheart.World.load(self.target).tick, self.world.tick)

    @unittest.skipUnless(
        hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_NONBLOCK"),
        "guarded alias loads unsupported",
    )
    def test_guarded_alias_roundtrip(self):
        self.create_alias()
        self.world.tick += 1
        self.world.save(self.alias)
        self.assertEqual(worldheart.World.load(self.alias).tick, self.world.tick)
        self.assertTrue(os.path.islink(self.alias))
        self.assertEqual(os.readlink(self.alias), "target.wh")


if __name__ == "__main__":
    unittest.main()
