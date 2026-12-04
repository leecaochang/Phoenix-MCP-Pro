"""The authoring hook Pro's edition spec hands the core, bound to split_authoring at registration.

edition_active stays import-light, and split_authoring needs the core's capability and request
modules, which import the edition themselves. So the spec carries this forwarder, and
registration binds it once the core is loaded.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any


class SplitFileAuthoring:
    """Forwards each yaml_includes authoring call to the bound module; unbound, every call fails."""

    def __init__(self) -> None:
        self.implementation: ModuleType | None = None

    def __getattr__(self, name: str) -> Any:
        implementation = self.__dict__.get("implementation")
        if implementation is None:
            raise RuntimeError("split-file authoring was called before Pro's registration bound it")
        return getattr(implementation, name)


SPLIT_FILE_AUTHORING = SplitFileAuthoring()
