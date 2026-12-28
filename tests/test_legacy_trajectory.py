"""Compare legacy mode against the exact rc1 predecessor, not canonical physics.

The pinned source fixture is byte-identical to worldheart_v02_1.py at
75459811f4e5b165a71347cfa0d7d5cb9a5acb76. It is intentionally not a live
module or a network dependency. Only synthetic trusted checkpoints are used.
The comparison is old/new on equivalent paths, not uninterrupted vs restored:
legacy pickle recovery is known to change set iteration order.
"""
import hashlib
import os
from pathlib import Path
import pickle
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "worldheart_rc1_7545981.py.txt"
BLOB = "cea227b67982cb5624bfb3b65e84ec5b2633d754"

WORKER = r"""
from dataclasses import asdict
import copy
from pathlib import Path
import pickle
import sys

module_dir, data_dir, action, seed, checkpoint, output = sys.argv[1:]
sys.path.insert(0, module_dir)
import worldheart_v02_1 as wh

def snapshot(w):
    state = vars(w).copy()
    state.pop("_disk_writes_enabled", None)
    state["rng"] = w.rng.getstate()
    # Legacy consumes set iteration order, so preserve it in this witness.
    state["nodes"] = [(n.value, n.charge, n.mark, tuple(n.edges)) for n in w.nodes]
    state["structures"] = [(sid, asdict(s)) for sid, s in w.structures.items()]
    state["events"] = [e for e in w.events if e["kind"] != "CHECKPOINT"]
    return copy.deepcopy(state)

wh.SAVE_DIR = data_dir
if hasattr(wh, "CANONICAL_SAVE_DIR"):
    wh.CANONICAL_SAVE_DIR = str(Path(data_dir).parent / "unused-canonical")
if action == "genesis":
    w = wh.World(int(seed))
    w._disk_writes_enabled = False
    trace = [snapshot(w)]
    for step in range(1, 36):
        w.transition()
        if step == 10:
            w._disk_writes_enabled = True
            w.save(checkpoint)
            w._disk_writes_enabled = False
        trace.append(snapshot(w))
else:
    w = wh.World.load(checkpoint)
    w._disk_writes_enabled = False
    trace = [snapshot(w)]
    for _ in range(25):
        w.transition()
        trace.append(snapshot(w))
if hasattr(wh, "LEGACY_ORDERING"):
    assert w.ordering_mode == wh.LEGACY_ORDERING
    assert "_ordering_mode" not in vars(w)
with open(output, "xb") as f:
    pickle.dump(trace, f, protocol=pickle.HIGHEST_PROTOCOL)
"""


class LegacyTrajectory(unittest.TestCase):
    def test_pinned_rc1_legacy_genesis_and_checkpoint_parity(self):
        source = FIXTURE.read_bytes()
        header = ("blob %d" % len(source)).encode("ascii") + b"\0"
        self.assertEqual(hashlib.sha1(header + source).hexdigest(), BLOB)
        for seed in range(4):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                old = root / "rc1"
                old.mkdir()
                (old / "worldheart_v02_1.py").write_bytes(source)

                def run(label, module_dir, action, checkpoint):
                    data = root / label
                    data.mkdir()
                    output = data / "trace.pkl"
                    subprocess.run(
                        [sys.executable, "-c", WORKER, str(module_dir),
                         str(data), action, str(seed), str(checkpoint), str(output)],
                        cwd=td, env={**os.environ, "PYTHONHASHSEED": "11"},
                        check=True, capture_output=True, timeout=30,
                    )
                    with output.open("rb") as f:
                        return pickle.load(f)

                old_path = root / "old-genesis" / "checkpoint.wh"
                new_path = root / "new-genesis" / "checkpoint.wh"
                old_direct = run("old-genesis", old, "genesis", old_path)
                new_direct = run("new-genesis", ROOT, "genesis", new_path)
                old_bytes, new_bytes = old_path.read_bytes(), new_path.read_bytes()
                old_resume = run("old-resume", old, "resume", old_path)
                new_resume = run("new-resume", ROOT, "resume", old_path)
                reverse = run("reverse-resume", old, "resume", new_path)
                for label, left, right, count in (
                    ("genesis", old_direct, new_direct, 36),
                    ("same historical save", old_resume, new_resume, 26),
                    ("old reader of candidate save", old_resume, reverse, 26),
                ):
                    self.assertEqual(len(left), count)
                    self.assertEqual(len(right), count)
                    for step, (a, b) in enumerate(zip(left, right)):
                        self.assertTrue(a == b, (seed, label, step))
                self.assertEqual(old_path.read_bytes(), old_bytes)
                self.assertEqual(new_path.read_bytes(), new_bytes)
                self.assertFalse((root / "unused-canonical").exists())


if __name__ == "__main__":
    unittest.main()
