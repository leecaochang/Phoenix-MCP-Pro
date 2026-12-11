"""Every Pro summary template the core carries is one Pro's code can emit.

The templates live in the core's catalogs for both editions, so a name left behind by a renamed or
removed Pro feature would stay translated and unused. Pro builds some names from parts
(f"{key}.device"), so a name counts when a literal, or a pattern whose parts are literals, makes it.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re

import pytest

from custom_components.phoenix_mcp import pro
from custom_components.phoenix_mcp.edition_types import PRO_SUMMARY_KEYS


def _emitted(sources: list[str], names: frozenset[str]) -> set[str]:
    """The names these modules can write: their string literals, and their f-strings filled with those literals.

    A pattern that starts with a value (f"{key}.device") takes that value from its own module, or every
    name another module writes would count with the suffix too.
    """
    trees = [list(ast.walk(ast.parse(source))) for source in sources]
    own = [{node.value for node in tree if isinstance(node, ast.Constant) and isinstance(node.value, str)} for tree in trees]
    everywhere = set().union(*own)
    made = names & everywhere
    for tree, literals in zip(trees, own, strict=True):
        for node in tree:
            if not isinstance(node, ast.JoinedStr) or not any(isinstance(part, ast.Constant) for part in node.values):
                continue
            pattern = "".join(re.escape(str(part.value)) if isinstance(part, ast.Constant) else r"([a-z_.]+)" for part in node.values)
            fill = everywhere if isinstance(node.values[0], ast.Constant) else literals
            made |= {name for name in names if (found := re.fullmatch(pattern, name)) and set(found.groups()) <= fill}
    return made


def _sources() -> list[str]:
    return [path.read_text(encoding="utf-8") for path in sorted(Path(pro.__file__).parent.glob("*.py"))]


def test_every_pro_summary_key_is_one_pro_code_emits():
    assert sorted(PRO_SUMMARY_KEYS - _emitted(_sources(), PRO_SUMMARY_KEYS)) == []


@pytest.mark.parametrize("stale", ["file.renamed", "file.create.device", "yaml.patch.move", "health_repair.gone", "core_config.set.device"])
def test_a_key_no_code_emits_is_found(stale):
    assert _emitted(_sources(), frozenset({stale})) == set()
