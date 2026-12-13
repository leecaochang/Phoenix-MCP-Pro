#!/usr/bin/env python3
"""Build Phoenix MCP Pro from a Phoenix MCP commit plus this repository's overlay.

The core comes from the tracked files at one commit of the Phoenix MCP checkout (``git archive``),
never from its working tree, so uncommitted or ignored files cannot enter a release. The overlay
adds Pro's code and tests and replaces exactly the two edition files; every Guide page and panel
string already lives in the core. The result is the integration under ``custom_components/`` and
``PROVENANCE.json``, which names the core commit and hashes every shipped file.

The overlay's backend (``overlay/backend``) is kept on the machine that develops Pro; the
repository publishes the identical shipped copy instead, so a checkout without the overlay's
backend builds from ``custom_components/phoenix_mcp/pro`` and ``edition_active.py``.

Usage:
    python scripts/build_pro.py [--core REF] [--version X.Y.Z[.N]] [--skip-tests]
    python scripts/build_pro.py --check [--core REF]   rebuild and compare, writing nothing

--check compares every shipped file, panel bundles and Guide files included, and exits 1 when any
file differs: a rebuild of the same core commit and overlay is byte-identical. It refuses
--skip-frontend, which leaves nothing in frontend/ to compare.

REF defaults to the core checkout's HEAD. The version defaults to the core manifest's, and with
--check to the one PROVENANCE.json records; a Pro-only fix adds a fourth part (2.4.0.1). The core
checkout defaults to ../phoenix-mcp, and its venv/ and node_modules/ are used for the build and the
tests.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OVERLAY = ROOT / "overlay"
OUTPUT = ROOT / "custom_components" / "phoenix_mcp"
PROVENANCE = ROOT / "PROVENANCE.json"
DEFAULT_CORE = ROOT.parent / "phoenix-mcp"

PACKAGE = Path("custom_components/phoenix_mcp")
PRO_NAME = "Phoenix MCP Pro"
PRO_URL = "https://github.com/leecaochang/Phoenix-MCP-Pro"
# Integrations only Pro code imports, which hassfest requires the manifest to name.
PRO_AFTER_DEPENDENCIES = ("config",)
# Overlay source > place in the assembled tree. The two edition files are the only replacements;
# everything else must be new, so the overlay can never silently patch core code.
# The backend overlay, or the shipped copy of it in a checkout that has none.
BACKEND = OVERLAY / "backend" if (OVERLAY / "backend").is_dir() else OUTPUT
REPLACED = {
    BACKEND / "edition_active.py": PACKAGE / "edition_active.py",
    OVERLAY / "frontend" / "edition" / "active.ts": Path("frontend_src/edition/active.ts"),
}
ADDED = {
    BACKEND / "pro": PACKAGE / "pro",
    OVERLAY / "frontend" / "pro": Path("frontend_src/pro"),
    OVERLAY / "tests" / "pro": Path("tests/pro"),
}
_VERSION = re.compile(r"^\d+\.\d+\.\d+(\.\d+)?$")


def fail(message: str) -> None:
    print(f"build_pro: {message}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list[str], cwd: Path, **kw) -> subprocess.CompletedProcess:
    print("build_pro: $", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, cwd=cwd, **kw)
    if result.returncode != 0:
        fail(f"{cmd[0]} exited {result.returncode}")
    return result


WORKTREE = "WORKTREE"


def export_worktree(core: Path, dest: Path) -> None:
    """Copy the core checkout's tracked and new, not ignored files, for iteration before a commit."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            cwd=core, capture_output=True, check=True).stdout.decode().split("\0")
    for name in filter(None, listed):
        source = core / name
        if source.is_symlink():
            fail(f"the core checkout holds a link: {name}")
        if source.is_file():
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest / name)


def core_commit(core: Path, ref: str) -> str:
    out = subprocess.run(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=core,
                         capture_output=True, text=True)
    if out.returncode != 0:
        fail(f"{ref!r} is not a commit in {core}")
    return out.stdout.strip()


def export_core(core: Path, commit: str, dest: Path) -> None:
    """Extract the tracked files of one commit; links and paths leaving the tree are refused."""
    archive = subprocess.run(["git", "archive", "--format=tar", commit], cwd=core, capture_output=True)
    if archive.returncode != 0:
        fail("git archive failed: " + archive.stderr.decode(errors="replace")[:500])
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        for member in tar.getmembers():
            if member.issym() or member.islnk() or Path(member.name).is_absolute() or ".." in Path(member.name).parts:
                fail(f"the core archive holds a link or an escaping path: {member.name}")
        tar.extractall(dest, filter="data")


def unmapped_overlay_files() -> list[str]:
    """Overlay files no map places in the tree: kept out of the build, so a silent skip would hide them."""
    files = {source.resolve() for source in REPLACED}
    folders = [source.resolve() for source in ADDED]
    stray = []
    for path in sorted(OVERLAY.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.name == ".DS_Store":
            continue
        real = path.resolve()
        if real not in files and not any(real.is_relative_to(folder) for folder in folders):
            stray.append(path.relative_to(ROOT).as_posix())
    return stray


def apply_overlay(tree: Path) -> None:
    if stray := unmapped_overlay_files():
        fail("the overlay holds files the build does not place: " + ", ".join(stray[:20])
             + "; add their folder to REPLACED or ADDED, or remove them")
    for source, target in REPLACED.items():
        if not (tree / target).is_file():
            fail(f"the core has no {target} to replace; the edition seam moved")
        shutil.copy2(source, tree / target)
    for source, target in ADDED.items():
        if not source.exists():
            continue
        if (tree / target).exists():
            fail(f"the core already has {target}; the overlay may only add it")
        shutil.copytree(source, tree / target, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))


def recorded_version() -> str | None:
    """The version PROVENANCE.json records for the committed build, or None without one.

    A Pro-only fix has a version the core manifest does not, so a rebuild to compare with takes this one.
    """
    if not PROVENANCE.exists():
        return None
    version = json.loads(PROVENANCE.read_text(encoding="utf-8")).get("version")
    return version if isinstance(version, str) else None


def set_manifest(tree: Path, version: str | None) -> str:
    path = tree / PACKAGE / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    version = version or manifest["version"]
    if not _VERSION.match(version):
        fail(f"version {version!r} is not X.Y.Z or X.Y.Z.N")
    manifest.update(name=PRO_NAME, version=version, documentation=PRO_URL, issue_tracker=f"{PRO_URL}/issues")
    manifest["after_dependencies"] = sorted({*manifest.get("after_dependencies", []), *PRO_AFTER_DEPENDENCIES})
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return version


def regenerate(tree: Path, core: Path) -> None:
    """Rewrite the generated files the edition changes, here the Tool Reference, before the panel build."""
    python = core / "venv" / "bin" / "python"
    run([str(python), "-c", "from tests.tool_reference_build import write; write()"], tree)


def list_in_git(tree: Path) -> None:
    """Give the assembled tree a git index, as CI's core checkout has one.

    The core's tests that list the repository's files read it, and skip without one; nothing is committed.
    """
    run(["git", "init", "--quiet", "."], tree)
    run(["git", "-c", "core.safecrlf=false", "add", "--all", "--", ".", ":!node_modules"], tree)


def build_frontend(tree: Path, core: Path) -> None:
    (tree / "node_modules").symlink_to(core / "node_modules")
    run(["npm", "run", "build"], tree, stdout=subprocess.DEVNULL)


def run_tests(tree: Path, core: Path) -> None:
    python = core / "venv" / "bin" / "python"
    # The checks Pro's CI runs before its tests, so a build that would fail there stops here.
    run([str(python), "-m", "pyflakes", str(PACKAGE), "tests"], tree)
    run([str(python), "-m", "mypy", str(PACKAGE)], tree)
    run(["npx", "tsc", "--noEmit", "-p", "tsconfig.json"], tree)
    run([str(python), "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider", "-n", "auto"], tree)
    run(["npx", "vitest", "run"], tree, stdout=subprocess.DEVNULL)


def file_hashes(package: Path) -> dict[str, str]:
    return {
        path.relative_to(package).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(package.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store"
    }


def provenance(commit: str, version: str, package: Path) -> dict:
    return {"core_repository": "https://github.com/leecaochang/Phoenix-MCP", "core_commit": commit,
            "version": version, "files": file_hashes(package)}


def compare(built: dict, committed: dict) -> list[str]:
    """The shipped files whose bytes differ; a file on one side only always differs."""
    ours, theirs = built["files"], committed.get("files", {})
    return [name for name in sorted(set(ours) | set(theirs)) if ours.get(name) != theirs.get(name)]


def report_check(built: dict, committed: dict) -> int:
    """Print what --check found and return its exit status: 0 when every file matches, 1 otherwise."""
    differ = compare(built, committed)
    if differ:
        print("build_pro: the committed build differs from a rebuild: " + ", ".join(differ[:20]), file=sys.stderr)
        return 1
    print("build_pro: the committed build matches a rebuild, panel bundles and Guide files included")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--core", default="HEAD",
                        help="core commit, tag or branch (default HEAD), or WORKTREE to iterate on uncommitted work")
    parser.add_argument("--core-repo", type=Path, default=DEFAULT_CORE, help="the Phoenix MCP checkout")
    parser.add_argument("--version", help="manifest version; defaults to the core's")
    parser.add_argument("--skip-tests", action="store_true", help="assemble and build only")
    parser.add_argument("--skip-frontend", action="store_true",
                        help="keep the core's committed panel bundle (for backend iteration with --keep)")
    parser.add_argument("--check", action="store_true",
                        help="rebuild and compare with the committed tree; exit 1 on a difference, 2 if only bundles differ")
    parser.add_argument("--keep", action="store_true", help="keep the assembled tree and print where")
    args = parser.parse_args()

    core = args.core_repo.resolve()
    if args.check and args.skip_frontend:
        fail("--check compares the panel bundles and Guide files, which --skip-frontend does not build; "
             "run --check without it")
    if args.core == WORKTREE and not (args.keep or args.skip_frontend):
        fail("--core WORKTREE builds a tree for iteration only; pass --keep")
    commit = WORKTREE if args.core == WORKTREE else core_commit(core, args.core)
    # The translated READMEs ship beside the integration, so a stale one stops the build. An iteration
    # tree ships nothing.
    from readme_i18n import check_all
    if commit != WORKTREE and check_all(core) != 0:
        fail("a translated README is out of date; fix it, then run scripts/readme_i18n.py --all")
    with tempfile.TemporaryDirectory(prefix="phoenix-pro-") as scratch:
        tree = Path(scratch) / "tree"
        tree.mkdir()
        if commit == WORKTREE:
            export_worktree(core, tree)
        else:
            export_core(core, commit, tree)
        apply_overlay(tree)
        version = set_manifest(tree, args.version or (recorded_version() if args.check else None))
        regenerate(tree, core)
        if args.skip_frontend:
            if not args.keep:
                fail("--skip-frontend builds a tree for iteration only; pass --keep")
        else:
            build_frontend(tree, core)
        list_in_git(tree)  # after the panel build, so the bundles it wrote are listed
        if not args.skip_tests and not args.check:
            run_tests(tree, core)
        built = provenance(commit, version, tree / PACKAGE)
        if args.skip_frontend:
            kept = ROOT / "build" / "tree"
            if kept.exists():
                shutil.rmtree(kept)
            shutil.copytree(tree, kept, symlinks=True)
            print(f"build_pro: iteration tree at {kept}; nothing written")
            return
        if args.check:
            committed = json.loads(PROVENANCE.read_text(encoding="utf-8")) if PROVENANCE.exists() else {}
            status = report_check(built, committed)
            if status:
                sys.exit(status)
            return
        if commit == WORKTREE:
            # Uncommitted core work never becomes a release; keep the tree for inspection only.
            kept = ROOT / "build" / "tree"
            if kept.exists():
                shutil.rmtree(kept)
            shutil.copytree(tree, kept, symlinks=True, ignore=shutil.ignore_patterns("node_modules"))
            print(f"build_pro: built from the core working tree, kept at {kept}; nothing written")
            return
        if OUTPUT.exists():
            shutil.rmtree(OUTPUT)
        shutil.copytree(tree / PACKAGE, OUTPUT, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        PROVENANCE.write_text(json.dumps(built, indent=2) + "\n", encoding="utf-8")
        if args.keep:
            kept = ROOT / "build" / "tree"
            if kept.exists():
                shutil.rmtree(kept)
            shutil.copytree(tree, kept, symlinks=True, ignore=shutil.ignore_patterns("node_modules"))
            print(f"build_pro: assembled tree kept at {kept}")
    print(f"build_pro: built {PRO_NAME} {version} from core {commit[:12]}")


if __name__ == "__main__":
    if os.environ.get("VIRTUAL_ENV") is None and sys.version_info < (3, 12):
        fail("Python 3.12 or newer is needed")
    main()
