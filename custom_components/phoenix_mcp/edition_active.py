"""The active edition: Phoenix MCP Pro.

The Pro build puts this file in place of the Marketplace edition's. Keep it import-light: tool
definitions and capability tables read it at import.
"""

from __future__ import annotations

from .edition_types import EDITION_PRO, EditionSpec
from .pro.ownership import async_setup_ownership_check

EDITION_SPEC = EditionSpec(name=EDITION_PRO, async_setup=async_setup_ownership_check)
