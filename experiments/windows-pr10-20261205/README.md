# PR #10: independent native Windows verification

**Tested target:** [PR #10](https://github.com/levelinglucy/Worldheart/pull/10), detached at [`f938541e9d70797075cf22db749fe965d94de189`](https://github.com/levelinglucy/Worldheart/commit/f938541e9d70797075cf22db749fe965d94de189), 2026-12-05 UTC. Windows build 10.0.26200, AMD64, native CPython 3.13.5 (MSC v.1943, 64-bit), local NTFS. `os.O_NOFOLLOW` and `os.O_NONBLOCK` were both absent. A fresh checkout was used, with fixtures under its independent temporary parent and a separate historical-format CLI control. Actual checkpoint folders weren't accessed or altered. No production code, settings, PR head, or merge state changed.

| Check | Observed result |
|---|---|
| Direct rolling replacement | Native `os.replace` called once: old tick 0 and complete staged tick 12 before replacement; complete tick 12, changed file identity, and no staging entry afterward. Named snapshot collision refused and preserved previous bytes. |
| Windows file sharing | Holding the primary open caused native replacement to refuse with a Windows file-access/sharing error. The old primary and complete staged candidate remained; retry refused to overwrite the staged file. |
| Controlled child process exits | Mid-staging (flushed partial JSON) and just before replacement (complete candidate): primary stayed byte-identical; resume+save refused to discard staging evidence. Just after native replacement: complete tick 15 loaded and staging was absent. These are three deliberately placed process exits, not power-loss tests. |
| Corrupt primary / future staged file | Invalid checksum caused CLI recovery to abort without fallback Genesis or promotion; primary and surviving valid staged bytes unchanged. |
| Hard links | Two real names were confirmed by identity and `st_nlink=2`; candidate load/save refused both as a single-linked checkpoint and did not split or modify them (tested through the usual latest path). |
| Research-only whole-folder copier | Safe refusal, wrong diagnostic: its `DirEntry.stat(follow_symlinks=False)` reports `st_nlink=0` (and zero device/inode), while `os.stat(entry.path, follow_symlinks=False)` reports 2. No copy published; source names and bytes unchanged. Directly checking the next guard also refused because no-follow/nonblocking flags are missing. Correcting stat collection alone cannot enable the copier on Windows. [CPython stat documentation](https://docs.python.org/3.13/library/os.html#os.DirEntry.stat). |
| Symbolic links and junctions | Native file/directory symlink creation blocked with WinError 1314; three independent cases skipped, not passed. A separate genuine NTFS directory **junction** was rejected for load/save. A mocked resolved alias verified the missing-flag path refuses before opening; this is not native symlink execution and does not certify the explicit API alias writer. |
| Legacy direct-file control | Historical CLI generated a trusted v0.2 fixture at seed 777, tick 0. A manual copy of these disposable files split the hard-link names without touching source identity/bytes. Candidate CLI recovered tick 0 and saved at tick 120; sibling bytes remained unchanged. This is not a supported copy-out facility or a full journal-preservation guarantee. |
| Disk journal | Normal direct save advanced the checkpoint and added an in-memory CHECKPOINT event, but did not create/append the disk journal when OS guards were unavailable. A preexisting synthetic journal was byte-identical afterward. Legacy CLI upstream tests expecting a new on-disk event failed for this reason. |

**Counts:** independent probe **8 passed, 1 failed, 3 skipped** (12 total); the failed test expected the unsupported copier to reach its missing-flags error, but the incorrect link-count refusal came first. Diagnostic follow-up **4/4 passed**. Pinned upstream suite was **not green**: 60 cases; unittest reported 2 failures, 16 errors and 35 skips. A case can both skip and error in cleanup, so these cannot be subtracted as disjoint categories. Errors include missing journal files, missing OS flags, unguarded symlink creation, and temporary-directory cleanup while a directory remained the test process's working directory. The upstream run is not a single cause diagnosis; see the redacted raw log.

**Review conclusion:** Keep PR #10 draft and unmerged. Ordinary trusted direct checkpoints have a usable narrow Windows path, but the journal parity, guarded file-symlink reads, and built-in full-folder copy-out are not supported on the tested setup. Fix the misleading scan diagnostic and document/test explicit Windows behavior; do not weaken the no-follow checks just to turn the suite green. Do not point these scripts at any actual saves. The results do not establish power-loss/fsync durability, multiwriter behavior, races with path changes, NTFS-wide guarantees, network filesystems, Pythonista, or safe loading of untrusted pickle.

## Reproduce

Save the two scripts in a fresh temporary research directory, outside the checkout, and run the following in PowerShell from that directory. Do not reuse any existing checkout or save directory. If PR #10 later moves, fetch the specific tested commit and keep the revision check.

```powershell
$rev = 'f938541e9d70797075cf22db749fe965d94de189'
$env:GIT_TERMINAL_PROMPT = '0'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
git init checkout
git -C checkout fetch --no-tags --depth 1 https://github.com/levelinglucy/Worldheart.git $rev
git -C checkout checkout --detach $rev
if ((git -C checkout rev-parse HEAD) -ne $rev) { throw 'Incorrect checkout' }
$env:TEMP = (Get-Location).Path
$env:TMP = $env:TEMP
python -B .\windows_pr10_probe.py .\checkout
python -B .\windows_pr10_followup.py .\checkout
Push-Location checkout
try { python -B -m unittest discover -s tests -v } finally { Pop-Location }
```

The first script intentionally retains its original failing expectation as evidence; the second distinguishes the two refusal gates without editing the target. Local log paths are redacted. SHA-256 of exact UTF-8/LF scripts executed:

- `windows_pr10_probe.py`: `129da406f02414b93eea2d3c5f508581cd5cac53ce731ea2f9471ad1acc64bbf`
- `windows_pr10_followup.py`: `49190b337f7bc86ba68197fd22d3209bdf41c87bd6cd43d45c77e2df8f834a65`

[Initial probe output](./probe.log) · [Follow-up output](./followup.log) · [Pinned upstream suite output](./upstream.log).
