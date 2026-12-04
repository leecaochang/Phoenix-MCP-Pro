"""Pro's tool definitions and capabilities: declarative data, read by the core tables at import."""

from __future__ import annotations

from types import MappingProxyType

from ..edition_types import EditionCapability

CAP_FILE_WRITE = "cap_file_write"

CAPABILITIES = (
    # Files under www/ are served to every browser at /local/, and a theme or a custom template
    # changes what every dashboard shows, so writing them is a system change.
    EditionCapability(CAP_FILE_WRITE, "system"),
)

WRITE_FILE = "write_file"

TOOL_DEFS = (
    {
        "name": WRITE_FILE,
        "description": (
            "Create or replace a UTF-8 text file under www/, themes/ or custom_templates/ in the Home "
            "Assistant configuration directory. Read the file first with read_file and pass its "
            "content_hash as expected_hash; pass an empty expected_hash to create a file that does not "
            "exist yet. Files under www/ are served to every browser at /local/. Writing a theme "
            "reloads themes. Content that looks like a credential is refused: keep secrets in "
            "secrets.yaml. The previous content is kept in Changes and can be restored."
        ),
        "cap": CAP_FILE_WRITE,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path relative to the configuration directory, such as www/cards/clock.js.",
                },
                "content": {"type": "string", "description": "The whole new content of the file."},
                "expected_hash": {
                    "type": "string",
                    "description": "content_hash from read_file, or an empty string to create a new file.",
                },
            },
            "required": ["path", "content", "expected_hash"],
        },
    },
)

TOOL_ANNOTATIONS = MappingProxyType({
    WRITE_FILE: {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
})

TOOL_EXAMPLES = MappingProxyType({
    WRITE_FILE: {"path": "www/cards/clock.js", "content": "customElements.define('clock-card', class extends HTMLElement {});\n",
                 "expected_hash": ""},
})
