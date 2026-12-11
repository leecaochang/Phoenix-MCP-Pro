# Phoenix MCP Pro

**English** | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro is [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) without the restrictions placed by Home Assistant's Marketplace. It is the same integration, built from the same code, with the same access keys, permissions, guardrails, and approvals.

## What Pro adds

- Change configuration.yaml and the YAML files it includes, in whole or one key at a time, and create and replace text files for custom cards, themes, and templates. Most changes can be restored from Changes.
- Change ESPHome device files through the Device Builder: edit, create, restore, archive, and rename them, add components and automations, and store values in the ESPHome secrets.yaml. A secret's value is typed by you when you approve, never by the agent.
- Change automations, scripts, and scenes in files that configuration.yaml includes.
- Change the home location, time zone, country, currency, language, and unit system. Every change waits for your approval.
- More Health repairs for findings that need a YAML edit, such as excluding a noisy entity from the Recorder, removing trusted networks, or moving a password into secrets.yaml.
- Reinstall an integration from the Marketplace at its installed version, to repair missing or damaged files. Every reinstall waits for your approval.
- Keep an Agent Chat reply running while its page is hidden.
- Capture debug logs from every integration, for the access keys you let read them.

## Install

Pro replaces the Marketplace edition; the two can't be installed side by side. The Marketplace uninstalls Phoenix MCP only after you delete its integration. Deleting the integration revokes your access keys and removes your AI provider accounts. It also clears the settings for the Health Checkup, Voice Agent, Assist, AI tasks, and decision provider. Guardrails, other settings, logs, and change history stay, and Pro picks them up.

If you haven't installed the Marketplace edition, skip to step 3.

1. In Settings > Devices & services, delete the Phoenix MCP integration.
2. In the Marketplace, open Phoenix MCP and uninstall it.
3. In the Marketplace, open **Add from link**, enter `https://github.com/leecaochang/Phoenix-MCP-Pro` as the **GitHub link**, and select **Add**.
4. Install Phoenix MCP Pro, then restart Home Assistant.
5. In Settings > Devices & services, add Phoenix MCP. Then add your AI provider accounts again and create a new access key for each app.

Settings > General > About in the Phoenix panel shows which edition is running.

To go back, delete the integration, uninstall Phoenix MCP Pro in the Marketplace, and install Phoenix MCP. Then restart Home Assistant, add the integration, and set up your accounts and keys again.

## Versions

Pro is released together with Phoenix MCP and carries the same version. A fix that only Pro needs adds a fourth number, such as 3.0.0.1.

## Documentation and issues

The Guide inside the panel documents both editions; sections that need Pro are marked PRO. Report issues with Pro's own tools here, and everything else in [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
