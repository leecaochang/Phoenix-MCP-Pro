"""Guard Phoenix MCP Pro's translated READMEs against drift from the English README.

Runs the Phoenix MCP checker (scripts/readme_i18n_stamp.py in the core checkout) on this
repository's READMEs, so both editions keep one set of rules: every English block has a
translated twin stamped from the English it was translated from, the structure matches, and
URLs, code, numbers and product names stay as in English. The fingerprints live in
scripts/readme_i18n_source_hashes.json; build_pro.py runs the check first.

Run: python scripts/readme_i18n.py --check --all     verify every translation
     python scripts/readme_i18n.py --all             stamp after reviewing changed translations
     python scripts/readme_i18n.py ja                stamp one language
Pass --core-repo PATH before the other arguments when the core checkout is not ../phoenix-mcp.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CORE = ROOT.parent / "phoenix-mcp"
BASELINE = ROOT / "scripts" / "readme_i18n_source_hashes.json"


def load_checker(core: Path) -> ModuleType:
    """The core's README checker, pointed at this repository's READMEs and baseline."""
    script = core / "scripts" / "readme_i18n_stamp.py"
    if not script.is_file():
        raise SystemExit(f"readme_i18n: no README checker at {script}")
    spec = importlib.util.spec_from_file_location("pro_readme_i18n_stamp", script)
    assert spec is not None and spec.loader is not None
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checker.REPO = ROOT
    checker.SOURCE = ROOT / "README.md"
    checker.TRANSLATIONS = {language: ROOT / path.name for language, path in checker.TRANSLATIONS.items()}
    checker.BASELINE = BASELINE
    checker.COMMENT = ("Fingerprints of each English README block of Phoenix MCP Pro and its localized "
                       "counterpart. Written and checked by scripts/readme_i18n.py.")
    if "Phoenix MCP Pro" not in checker.PROTECTED:
        checker.PROTECTED = ("Phoenix MCP Pro", *checker.PROTECTED)
    return checker


def check_all(core: Path) -> int:
    """0 when every translated README matches the English one, else 1 after printing why."""
    checker = load_checker(core)
    return max(checker.check(language) for language in checker.TRANSLATIONS)


def main() -> int:
    args = sys.argv[1:]
    core = DEFAULT_CORE
    if args[:1] == ["--core-repo"] and len(args) > 1:
        core, args = Path(args[1]).resolve(), args[2:]
    checker = load_checker(core)
    sys.argv = [sys.argv[0], *args]
    return checker.main()


if __name__ == "__main__":
    sys.exit(main())
