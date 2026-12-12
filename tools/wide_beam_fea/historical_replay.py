"""Read-only audit of archived schema /1 wide-beam receipts on their original locked source.

Receipts written before the prospective signed-mapping/nonuniform-readout checks carry schema
``mirum-local-wide-beam-fea-pilot/1`` (pilot) or ``mirum-cad-wide-beam-score/1`` (CLI). They are not
re-identified as the current solver. Instead:

1. ``export`` writes ``git archive`` of the pinned commit (or an ancestor of it) into a new directory and
   requires every locked source to match the archived receipts' SHA-256 values exactly.
2. ``verify`` checks the receipt digest, STEP digest and every receipt-bound source against that export, then
   runs the receipt's original verifier from the exported source in the original qualified image, selected by
   image ID, with no network, no pull, a read-only root filesystem and read-only mounts.

Nothing here relaxes a digest, edits an archived artifact or contacts a network service. Git is used only on
the local repository. Run with ``python -m tools.wide_beam_fea.historical_replay --help``; host-side steps
need only the standard library, git and docker.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile


ROOT = Path(__file__).resolve().parents[2]
PINNED_COMMIT = "65c62e02fb3d989a387ce0545d8298aa561f8394"
IMAGE_ID = "sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171"
PLATFORM = "linux/amd64"
# Exactly the sources_sha256 identity in docs/cad-evaluations/wide-beam-evidence/{6mm,8mm}.json.
LOCKED_SOURCES = {
    "backend/cad_evaluations/stiffness_geometry.py": "d0c75d9972080670def57bc9486e83034c483b351b8eddd5753f2c06dcc6ccea",
    "backend/verification/solid_set.py": "89403dfad23809fd8c69462ddadd87692e2cb5ed5368443f837c2b5f8e89bd14",
    "docs/cad-evaluations/wide-beam-qualification.md": "8aabd3bad773103b9bb440527efb20897f9435fb80dca075fa090b26661cba54",
    "tools/wide_beam_fea/Dockerfile": "3541a17b4609245bd694d9e4f184a9700dac956283422714a1610c2bba769d8a",
    "tools/wide_beam_fea/debian-additions.lock": "3d1bd254b5f26a333dd3520f969e1a3a9f3b7623674c13e7c48df90711f804f1",
    "tools/wide_beam_fea/model.py": "8c6abee10694d56a6e4b677e147e0a38d7d20fe44ab4ba75eee732194f1a9831",
    "tools/wide_beam_fea/primary.py": "9bf03dbf74101a084a695365f4b88194b289a238887109c252892753c0aa5338",
    "tools/wide_beam_fea/reference.py": "2e2bb54b4bb1ae226bc3e224aead3397b83790f95e9da87cc022b124f4ff76bb",
    "tools/wide_beam_fea/replay.py": "d6f61f3e274517a16f21a19595ccf0d5f0129fb1a92629e5ae0b947d11a9119f",
}
# Each historical schema is audited only by the verifier that wrote it, run from the exported source.
VERIFIERS = {
    "mirum-local-wide-beam-fea-pilot/1": ("python", "-m", "tools.wide_beam_fea.replay", "verify"),
    "mirum-cad-wide-beam-score/1": ("python", "-m", "cad_evaluations.wide_beam", "verify"),
}
MANIFEST_SCHEMA = "mirum-wide-beam-historical-source/1"
MAX_ARCHIVE_BYTES = 4 * 1024 ** 3
_SHA1 = re.compile(r"[0-9a-f]{40}")


class HistoricalError(ValueError):
    pass


def file_sha256(path):
    sha = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def document_sha256(document):
    # Identical canonical form to tools.wide_beam_fea.model.document_sha256.
    raw = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def manifest_path(dest):
    dest = Path(dest)
    return dest.with_name(dest.name + ".manifest.json")


def _relative(name):
    """Return safe relative parts of a repository path, or fail closed."""
    path = PurePosixPath(name)
    if (not name or "\\" in name or ":" in name or path.is_absolute()
            or any(part in ("", ".", "..") for part in path.parts)):
        raise HistoricalError(f"unsafe_path: {name}")
    return path.parts


def _git(repo, *args, popen=False, **kwargs):
    # Local object store only: no remote, no credential prompt, no partial-clone lazy fetch, LF output.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"}
    command = ["git", "-C", str(repo), "-c", "core.autocrlf=false", "-c", "core.eol=lf", *args]
    return (subprocess.Popen if popen else subprocess.run)(command, env=env, **kwargs)


def resolve_commit(repo, commit=PINNED_COMMIT, *, pinned=PINNED_COMMIT):
    """Resolve to a full commit ID equal to, or an ancestor of, the pinned commit."""
    found = _git(repo, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}",
                 capture_output=True, text=True)
    sha = found.stdout.strip()
    if found.returncode or not _SHA1.fullmatch(sha):
        raise HistoricalError(f"unknown_commit: {commit}")
    if sha != pinned:
        lineage = _git(repo, "merge-base", "--is-ancestor", sha, pinned, capture_output=True)
        if lineage.returncode:
            raise HistoricalError(f"commit_not_pinned_or_ancestor: {sha}")
    return sha


def tree_hashes(directory):
    directory = Path(directory)
    hashes = {}
    for parent, dirs, files in os.walk(directory):
        dirs.sort()
        for name in sorted(files):
            path = Path(parent) / name
            if path.is_symlink():
                raise HistoricalError(f"unexpected_link: {path}")
            hashes[path.relative_to(directory).as_posix()] = file_sha256(path)
    return hashes


def _locked_mismatches(hashes, locked):
    return sorted(path for path, sha in locked.items() if hashes.get(path) != sha)


def export_source(dest, *, repo=ROOT, commit=PINNED_COMMIT, pinned=PINNED_COMMIT, locked=LOCKED_SOURCES):
    """Write ``git archive <commit>`` to a new directory and require the locked source identity."""
    dest, manifest = Path(dest), manifest_path(dest)
    if dest.exists() or manifest.exists():
        raise HistoricalError("export_target_exists")
    sha = resolve_commit(repo, commit, pinned=pinned)
    dest.mkdir(parents=True)
    hashes, skipped, total = {}, [], 0
    archive = _git(repo, "archive", "--format=tar", sha, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   popen=True)
    try:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as tar:
            for member in tar:
                parts = _relative(member.name)
                if member.isdir():
                    dest.joinpath(*parts).mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    # Links and submodules are not materialized; a locked source among them fails below.
                    skipped.append("/".join(parts))
                    continue
                total += member.size
                if total > MAX_ARCHIVE_BYTES:
                    raise HistoricalError("archive_size_limit")
                target = dest.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                sha256 = hashlib.sha256()
                with tar.extractfile(member) as source, target.open("xb") as output:
                    for chunk in iter(lambda: source.read(1 << 20), b""):
                        sha256.update(chunk)
                        output.write(chunk)
                hashes["/".join(parts)] = sha256.hexdigest()
                target.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
                             | (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH if member.mode & 0o100 else 0))
            archived_commit = tar.pax_headers.get("comment")
    finally:
        archive.stdout.close()
        error = archive.stderr.read().decode(errors="replace")
        archive.stderr.close()
        code = archive.wait()
    if code:
        raise HistoricalError(f"git_archive_failed: {error.strip()}")
    if archived_commit != sha:
        raise HistoricalError("archive_commit_mismatch")
    mismatched = _locked_mismatches(hashes, locked)
    if mismatched:
        raise HistoricalError(f"locked_source_mismatch: {', '.join(mismatched)}")
    record = {"schema": MANIFEST_SCHEMA, "commit": sha, "pinned_commit": pinned, "image_id": IMAGE_ID,
              "locked_sources_sha256": dict(locked), "tree_sha256": document_sha256(hashes),
              "files": len(hashes), "skipped_non_files": skipped}
    with manifest.open("x", encoding="utf-8") as output:
        output.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def check_source(source_dir, *, pinned=PINNED_COMMIT, locked=LOCKED_SOURCES):
    """Recheck that an export is unchanged since ``export_source`` wrote it."""
    manifest = manifest_path(source_dir)
    try:
        record = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HistoricalError("source_manifest_missing") from exc
    if (record.get("schema") != MANIFEST_SCHEMA or record.get("pinned_commit") != pinned
            or record.get("locked_sources_sha256") != locked or record.get("image_id") != IMAGE_ID):
        raise HistoricalError("source_manifest_identity")
    hashes = tree_hashes(source_dir)
    if document_sha256(hashes) != record.get("tree_sha256") or _locked_mismatches(hashes, locked):
        raise HistoricalError("source_tree_changed")
    return record, hashes


def check_receipt(receipt, step, source_dir, *, pinned=PINNED_COMMIT, locked=LOCKED_SOURCES):
    """Host-side checks that bind an archived receipt to the exported original source."""
    source, hashes = check_source(source_dir, pinned=pinned, locked=locked)
    record = json.loads(Path(receipt).read_text(encoding="utf-8"))
    schema = record.get("schema")
    if schema not in VERIFIERS:
        raise HistoricalError(f"not_historical_schema: {schema}")
    binding = record.get("binding")
    if not isinstance(binding, dict):
        raise HistoricalError("receipt_binding")
    step_sha256 = file_sha256(step)
    if step_sha256 != binding.get("step_sha256"):
        raise HistoricalError("stale_step")
    claimed = record.pop("receipt_sha256", None)
    if claimed != document_sha256(record):
        raise HistoricalError("receipt_digest")
    sources = binding.get("sources_sha256")
    if not isinstance(sources, dict) or any(sources.get(path) != sha for path, sha in locked.items()):
        raise HistoricalError("receipt_not_locked_identity")
    for path, sha in sorted(sources.items()):
        _relative(path)
        if hashes.get(path) != sha:
            raise HistoricalError(f"archived_source_mismatch: {path}")
    return {"schema": schema, "receipt_sha256": claimed, "step_sha256": step_sha256,
            "source_commit": source["commit"], "verifier": list(VERIFIERS[schema])}


def _mount(source, target):
    source = str(Path(source).resolve())
    if "," in source or "=" in source:
        raise HistoricalError(f"unsupported_mount_path: {source}")
    return ["--mount", f"type=bind,source={source},target={target},readonly"]


def docker_argv(source_dir, receipt, step, verifier, artifacts=None):
    argv = ["docker", "run", "--rm", "--pull", "never", "--network", "none", "--platform", PLATFORM,
            "--memory", "8g", "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "-w", "/workspace",
            *_mount(source_dir, "/workspace"), *_mount(receipt, "/evidence/receipt.json"),
            *_mount(step, "/evidence/input.step")]
    if artifacts is not None:
        argv += _mount(artifacts, "/artifacts")
    argv += [IMAGE_ID, *verifier, "/evidence/input.step", "/evidence/receipt.json"]
    if artifacts is not None:
        argv += ["--artifacts", "/artifacts"]
    return argv


def check_image():
    found = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", IMAGE_ID],
                           capture_output=True, text=True)
    if found.returncode or found.stdout.split() != [IMAGE_ID, PLATFORM]:
        raise HistoricalError("qualified_image_unavailable_or_mismatched")


def verify(receipt, step, source_dir, artifacts=None, *, dry_run=False):
    checked = check_receipt(receipt, step, source_dir)
    argv = docker_argv(source_dir, receipt, step, checked["verifier"], artifacts)
    if dry_run:
        return {**checked, "docker_argv": argv}, 0
    check_image()
    completed = subprocess.run(argv, capture_output=True, text=True)
    sys.stderr.write(completed.stderr)
    return {**checked, "image_id": IMAGE_ID, "verifier_exit_code": completed.returncode,
            "verifier_output": completed.stdout.strip()}, completed.returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Write the pinned original source to a new directory")
    export.add_argument("dest", type=Path)
    export.add_argument("--repo", type=Path, default=ROOT)
    export.add_argument("--commit", default=PINNED_COMMIT, help="Pinned commit or one of its ancestors")
    audit = commands.add_parser("verify", help="Audit an archived receipt in the original qualified image")
    audit.add_argument("receipt", type=Path)
    audit.add_argument("step", type=Path)
    audit.add_argument("--source", type=Path, required=True, help="Directory written by export")
    audit.add_argument("--artifacts", type=Path)
    audit.add_argument("--dry-run", action="store_true", help="Run host checks and print the docker command")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            result, code = export_source(args.dest, repo=args.repo, commit=args.commit), 0
        else:
            result, code = verify(args.receipt, args.step, args.source, args.artifacts, dry_run=args.dry_run)
    except (HistoricalError, OSError, ValueError, tarfile.TarError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
