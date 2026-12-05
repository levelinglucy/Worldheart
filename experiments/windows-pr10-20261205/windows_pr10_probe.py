"""Synthetic, isolated regression probe for Worldheart PR #10; stdlib only.

Run with native Windows Python: python windows_pr10_probe.py PATH_TO_PINNED_CHECKOUT
Uses random disposable child directories, never a previous save or user data.
Force-exit stages exercise process interruption, not hard power loss.
"""
import ctypes
import hashlib
import importlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HEAD = "f938541e9d70797075cf22db749fe965d94de189"
REPO = Path(sys.argv.pop(1)).resolve()
DATA = "WORLDHEART_V02_DATA"
LATEST = "worldheart_v02_latest.wh"
EVENT = "worldheart_v02_events.jsonl"
VERIFY = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
if sys.platform != "win32" or VERIFY != HEAD:
    raise SystemExit("Native Windows and pinned revision required")
if subprocess.check_output(["git", "-C", str(REPO), "status", "--porcelain"], text=True).strip():
    raise SystemExit("Use a clean isolated checkout")
sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO))
wh = importlib.import_module("worldheart_v02_1")
copyout = importlib.import_module("experiments.offline_world_copy_spike")

def frozen(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()
            if p.is_file() and not p.is_symlink()}

def env_of(path):
    obj = json.loads(path.read_text(encoding="utf-8"))
    assert hashlib.blake2b(bytes.fromhex(obj["payload"]), digest_size=8).hexdigest() == obj["hash"]
    return obj["version"], obj["seed"], obj["tick"]

class WindowsCheckpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="worldheart-pr10-synthetic-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.data = self.root / DATA
        self.data.mkdir()
        self.latest = self.data / LATEST
        self.stage = self.data / (LATEST + ".tmp")
        self.env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        patch_dir = patch.object(wh, "SAVE_DIR", str(self.data))
        patch_dir.start()
        self.addCleanup(patch_dir.stop)
        self.world = wh.World(264101)
        self.world.save()
        self.before = frozen(self.data)
        self.assertEqual(env_of(self.latest), ("0.2.1-rc1", 264101, 0))
    def cli(self, cwd, commands, historical=False):
        return subprocess.run([sys.executable, "-B", str(REPO / (
            "Worldheart simulator" if historical else "worldheart_v02_1.py"))],
            input=commands, text=True, encoding="utf-8", errors="replace", cwd=cwd,
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=75)
    def link(self, link, target, directory=False):
        try:
            os.symlink(target, link, target_is_directory=directory)
        except OSError as exc:
            if exc.winerror in (1, 50, 1314):
                self.skipTest(f"Windows symlink creation unavailable (WinError {exc.winerror})")
            raise
    def interrupt(self, stage):
        child = """
import os, sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import worldheart_v02_1 as wh
wh.SAVE_DIR = str(Path.cwd() / wh.SAVE_DIR)
w=wh.World.load()
w.tick=15
mode=sys.argv[2]
if mode=='partial':
    def dumping(obj, stream):
        stream.write('{"version":')
        stream.flush()
        os.fsync(stream.fileno())
        os._exit(71)
    wh.json.dump=dumping
else:
    replace=os.replace
    def stop(src,dst):
        if mode=='after':
            replace(src,dst)
        os._exit(71)
    wh.os.replace=stop
w.save()
"""
        c = subprocess.run([sys.executable, "-B", "-c", child, str(REPO), stage],
            cwd=self.root, env=self.env, capture_output=True, timeout=45)
        self.assertEqual(c.returncode, 71, c.stderr.decode(errors="replace"))
    def test_regular_rollover_uses_native_replace_once(self):
        initial_id = self.latest.stat().st_ino
        native = os.replace
        self.world.tick = 12
        calls = []
        def observe(source, dest):
            calls.append((Path(source), Path(dest)))
            self.assertEqual(env_of(self.latest)[2], 0)
            self.assertEqual(env_of(self.stage)[2], 12)
            native(source, dest)
            self.assertEqual(env_of(self.latest)[2], 12)
        with patch.object(wh.os, "replace", side_effect=observe):
            self.world.save()
        self.assertEqual(calls, [(self.stage, self.latest)])
        self.assertFalse(self.stage.exists())
        self.assertNotEqual(self.latest.stat().st_ino, initial_id)
        self.assertEqual(wh.World.load().tick, 12)
    def test_native_sharing_failure_preserves_primary_and_stage(self):
        self.world.tick = 12
        with self.latest.open("rb"):
            with self.assertRaises(OSError) as raised:
                self.world.save()
        self.assertIn(raised.exception.winerror, (5, 32, 33))
        self.assertEqual(env_of(self.stage)[2], 12)
        self.assertEqual(wh.World.load().tick, 0)
        self.assertEqual(frozen(self.data)[LATEST], self.before[LATEST])
        with self.assertRaises(FileExistsError):
            self.world.save()
    def test_relative_symlink_load_refuses_but_explicit_api_save_keeps_alias(self):
        alias = self.data / "portable.wh"
        self.link(alias, LATEST)
        original = os.readlink(alias)
        with self.assertRaisesRegex(OSError, "no safe descriptor flags"):
            wh.World.load(str(alias))
        self.assertEqual(frozen(self.data), self.before)
        self.world.tick = 7
        self.world.save(str(alias))
        self.assertTrue(alias.is_symlink())
        self.assertEqual(os.readlink(alias), original)
        self.assertEqual(wh.World.load().tick, 7)
        self.assertFalse(self.stage.exists())
    def test_symlink_path_refusals_are_nonmutating(self):
        for name,target in (("absolute.wh", self.latest),("missing.wh","none.wh"),
                            ("local.wh",LATEST),("chain.wh","local.wh")):
            self.link(self.data / name, target)
        for name in ("absolute.wh","missing.wh","chain.wh"):
            for op in (wh.World.load, self.world.save):
                with self.subTest(name=name,operation=op.__name__), self.assertRaises(OSError):
                    op(str(self.data/name))
        self.assertEqual(frozen(self.data), self.before)
    def test_symlinked_ancestor_refused(self):
        linked = self.root / "redirected"
        self.link(linked, self.data, directory=True)
        for op in (wh.World.load, self.world.save):
            with self.assertRaisesRegex(OSError, "symlinked parent or ancestor"):
                op(str(linked/LATEST))
        self.assertEqual(frozen(self.data), self.before)
    def test_hard_link_load_save_and_research_copy_out_refuse(self):
        sibling = self.data / "same-checkpoint.wh"
        os.link(self.latest, sibling)
        before = frozen(self.data)
        self.assertEqual(self.latest.stat().st_nlink, 2)
        self.assertTrue(os.path.samefile(self.latest, sibling))
        for op in (wh.World.load, self.world.save):
            with self.assertRaisesRegex(OSError, "single-linked"):
                op()
        dest = self.root / "candidate-roots"
        dest.mkdir()
        with self.assertRaisesRegex(OSError, "safe no-follow/nonblocking read flags unavailable"):
            copyout.prepare_offline_copy(self.data, dest)
        self.assertEqual(list(dest.iterdir()), [])
        self.assertTrue(os.path.samefile(self.latest, sibling))
        self.assertEqual(frozen(self.data), before)
    def test_named_collision_does_not_replace(self):
        named = Path(self.world.save_named("same"))
        before = frozen(self.data)
        self.assertEqual(named.stat().st_nlink, 1)
        self.assertEqual(env_of(named)[2], 0)
        with self.assertRaises(FileExistsError):
            wh.World(10).save_named("same")
        self.assertEqual(frozen(self.data), before)
    def assert_interrupted(self, mode):
        self.interrupt(mode)
        if mode == "after":
            self.assertFalse(self.stage.exists())
            self.assertEqual(env_of(self.latest)[2], 15)
            self.assertEqual(wh.World.load().tick, 15)
            self.assertEqual(frozen(self.data).get(EVENT), self.before.get(EVENT))
        else:
            self.assertEqual(env_of(self.latest)[2], 0)
            self.assertEqual(frozen(self.data)[LATEST], self.before[LATEST])
            if mode == "partial":
                self.assertEqual(self.stage.read_bytes(), b'{"version":')
            else:
                self.assertEqual(env_of(self.stage)[2], 15)
            before = frozen(self.data)
            proc = self.cli(self.root, "y\nq\n")
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn("Unresolved checkpoint temp", proc.stdout)
            self.assertEqual(frozen(self.data), before)
    def test_interrupted_while_staging(self):
        self.assert_interrupted("partial")
    def test_interrupted_before_replace(self):
        self.assert_interrupted("before")
    def test_interrupted_after_replace(self):
        self.assert_interrupted("after")
    def test_corrupt_primary_preserves_both_without_genesis(self):
        self.stage.write_bytes(self.latest.read_bytes())
        data = json.loads(self.latest.read_bytes())
        data["hash"] = "0000000000000000"
        self.latest.write_text(json.dumps(data), encoding="utf-8")
        before = frozen(self.data)
        proc = self.cli(self.root, "y\n777\ns\nq\n")
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("Checkpoint integrity failure", proc.stdout)
        self.assertIn("no new universe was started", proc.stdout)
        self.assertEqual(frozen(self.data), before)
    def test_manual_disposable_direct_copy_of_historical_fixture_resumes(self):
        old = self.root / "historical"
        new = self.root / "direct-control"
        old.mkdir()
        new.mkdir()
        proc = self.cli(old, "777\ns\nq\n", historical=True)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        source = old / DATA
        direct = new / DATA
        os.link(source / LATEST, source / "sibling.wh")
        before = frozen(source)
        # Independent direct-file control, not the PR's unsupported guarded copier.
        shutil.copytree(source, direct)
        self.assertEqual(frozen(direct), before)
        self.assertFalse(os.path.samefile(direct/LATEST, direct/"sibling.wh"))
        self.assertEqual((direct/LATEST).stat().st_nlink, 1)
        proc = self.cli(new, "y\nrun 1\nq\n")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("Recovered transition 0", proc.stdout)
        self.assertEqual(env_of(direct/LATEST), ("0.2.1-rc1",777,120))
        self.assertEqual(frozen(direct)["sibling.wh"], before["sibling.wh"])
        self.assertEqual(frozen(source), before)
        self.assertTrue(os.path.samefile(source/LATEST, source/"sibling.wh"))

if __name__ == "__main__":
    volume = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        str(Path(tempfile.gettempdir()).resolve().anchor), None, 0, None, None, None, volume, 64)
    print("revision:", VERIFY, flush=True)
    print("python:", sys.version, "|", platform.version(), platform.machine(), flush=True)
    print("filesystem:", volume.value if ok else "unavailable", flush=True)
    print("flags:", {n:getattr(os,n,None) for n in ("O_NOFOLLOW","O_NONBLOCK","O_BINARY")}, flush=True)
    unittest.main(verbosity=2)
