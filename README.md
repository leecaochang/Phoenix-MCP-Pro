# Phoenix MCP Pro

Phoenix MCP Pro is [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) without the limits of Home Assistant's Marketplace. It is the same integration, built from the same code, with the same access keys, permissions, MESA rules, and approvals. Pro adds the tools the Marketplace doesn't allow, such as editing YAML and files.

Every Pro tool sits behind its own capability, which is Deny for every access key and every persona until you change it.

## Install

Pro replaces the Marketplace edition; the two can't be installed side by side. Your access keys, settings, and history are kept, because Home Assistant stores them separately from the integration's files.

1. In the Marketplace, open Phoenix MCP and uninstall it. Don't delete the Phoenix MCP integration under Settings > Devices & services.
2. In the Marketplace, add `https://github.com/leecaochang/Phoenix-MCP-Pro` as a custom repository of the Integration type.
3. Install Phoenix MCP Pro, then restart Home Assistant.

Settings > General > About in the Phoenix panel shows which edition is running. If the Marketplace still tracks the Marketplace edition after you copied Pro's files in by hand, Pro raises a repair in Home Assistant: its next update would replace Pro.

To go back, uninstall Phoenix MCP Pro in the Marketplace and install Phoenix MCP again. Grants of Pro's capabilities are dropped, so they start at Deny if you return to Pro.

## Versions

Pro is released together with Phoenix MCP and carries the same version. A fix only Pro needs adds a fourth number, such as 2.4.0.1.

## Documentation and issues

The Guide inside the panel documents both editions; pages and sections that need Pro are marked PRO. Report issues with Pro's own tools here, and everything else in [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
