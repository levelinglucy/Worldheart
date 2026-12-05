"""Regression for Windows DirEntry.stat identity metadata in the research copier.

All files are disposable bytes, never real checkpoints or pickle inputs.
The injected DirEntry metadata models the observed Windows limitation, not
native Windows execution.
"""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from experiments import offline_world_copy_spike as copier


class MetadataProxy:
    def __init__(self, *, zero_direntry=False, missing_guards=False):
        self.zero_direntry = zero_direntry
        self.missing_guards = missing_guards

    def __getattr__(self, name):
        if self.missing_guards and name in ("O_NOFOLLOW", "O_NONBLOCK"):
            raise AttributeError(name)
        return getattr(os, name)

    def scandir(self, path):
        if not self.zero_direntry:
            return os.scandir(path)
        # Preserve actual names, path and mode/size; only identity fields
        # are zeroed as in the Windows investigation.
        entries = []
        with os.scandir(path) as iterator:
            for entry in iterator:
                metadata = entry.stat(follow_symlinks=False)
                zero = SimpleNamespace(
                    st_dev=0, st_ino=0, st_nlink=0,
                    st_mode=metadata.st_mode, st_size=metadata.st_size,
                    st_mtime_ns=metadata.st_mtime_ns,
                    st_ctime_ns=metadata.st_ctime_ns,
                )
                entries.append(SimpleNamespace(
                    name=entry.name, path=entry.path,
                    stat=lambda *, follow_symlinks=False, zero=zero: zero,
                ))
        class Scan:
            def __enter__(self):
                return iter(entries)
            def __exit__(self, *args):
                return False
        return Scan()


class CopyIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wh-copy-identity-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.source = home / "src" / copier.SAVE_DIR
        self.source.mkdir(parents=True)
        self.destination = home / "destination"
        self.destination.mkdir()
        self.latest = self.source / copier.SAVE_FILE
        self.latest.write_bytes(b"synthetic-checkpoint")
        self.alias = self.source / "historical.wh"
        try:
            os.link(self.latest, self.alias)
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest("hard links unavailable: " + str(exc))

    def test_native_scan_matches_path_metadata(self):
        observed = copier._scan_regular(self.source)
        for path in (self.latest, self.alias):
            self.assertEqual(observed[path.name], copier._identity(os.lstat(path)))
            self.assertEqual(observed[path.name][3], 2)

    def test_zero_direntry_identity_is_not_used(self):
        with mock.patch.object(copier, "os", MetadataProxy(zero_direntry=True)):
            observed = copier._scan_regular(self.source)
        for path in (self.latest, self.alias):
            self.assertEqual(observed[path.name], copier._identity(os.lstat(path)))

    def test_missing_guards_refuse_without_mutating_source_or_destination(self):
        before = {p.name: (p.read_bytes(), copier._identity(os.lstat(p)))
                  for p in (self.latest, self.alias)}
        with mock.patch.object(copier, "os", MetadataProxy(
                zero_direntry=True, missing_guards=True)):
            with self.assertRaisesRegex(OSError, "safe no-follow/nonblocking"):
                copier.prepare_offline_copy(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(before, {p.name: (p.read_bytes(), copier._identity(os.lstat(p)))
                                 for p in (self.latest, self.alias)})

    def test_single_link_still_refused(self):
        self.alias.unlink()
        with mock.patch.object(copier, "os", MetadataProxy(zero_direntry=True)):
            with self.assertRaisesRegex(OSError, "not multiply hard-linked"):
                copier._scan_regular(self.source)


if __name__ == "__main__":
    unittest.main()
