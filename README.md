# Phoenix MCP Pro

**English** | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro is [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) without the limits of Home Assistant's Marketplace. It is the same integration, built from the same code, with the same access keys, permissions, MESA rules, and approvals. Pro adds the tools the Marketplace doesn't allow, such as editing YAML and files.

Every Pro tool sits behind its own capability. It is Deny until you change it, except on a key whose persona includes it, where it starts at Confirm.

## What Pro adds

- Change configuration.yaml and the YAML files it includes, in whole or one key at a time, and create and replace text files for custom cards, themes, and templates. Every change can be restored from Changes.
- Change ESPHome device files through the Device Builder: edit, create, restore, archive, and rename them, add components and automations, and store values in the ESPHome secrets.yaml. A secret's value is typed by you when you approve, never by the agent.
- Change automations, scripts, and scenes in files that configuration.yaml includes.
- Change the home location, time zone, country, currency, language, and unit system. Every change waits for your approval.
- More Health repairs for findings that need a YAML edit, such as excluding a noisy entity from the Recorder, removing trusted networks, or moving a password into secrets.yaml.
- Keep an Agent Chat reply running while its page is hidden.
- Capture debug logs from every integration, for the access keys you let read them.

## Install

Pro replaces the Marketplace edition; the two can't be installed side by side. Your access keys, settings, and history are kept, because Home Assistant stores them separately from the integration's files.

1. In the Marketplace, open Phoenix MCP and uninstall it. Don't delete the Phoenix MCP integration under Settings > Devices & services.
2. In the Marketplace, open **Add from link**, enter `https://github.com/leecaochang/Phoenix-MCP-Pro` as the **GitHub link**, and select **Add**. If the Marketplace asks for the type, choose **Integration**. Adding needs a GitHub connection, which Home Assistant asks for when you select **Add**.
3. Install Phoenix MCP Pro, then restart Home Assistant.

Settings > General > About in the Phoenix panel shows which edition is running. If you install Pro without uninstalling Phoenix MCP first, Pro raises a repair in Home Assistant: the Marketplace still lists the Marketplace edition, so its next update would replace Pro.

To go back, uninstall Phoenix MCP Pro in the Marketplace and install Phoenix MCP again. Grants of Pro's capabilities are dropped. If you return to Pro, keys still on a persona that includes them get them back at Confirm, and the rest start at Deny.

## Versions

Pro is released together with Phoenix MCP and carries the same version. A fix only Pro needs adds a fourth number, such as 2.4.0.1.

## Documentation and issues

The Guide inside the panel documents both editions; pages and sections that need Pro are marked PRO. Report issues with Pro's own tools here, and everything else in [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
