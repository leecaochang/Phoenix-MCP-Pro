# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | **简体中文** | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro 是不受 Home Assistant Marketplace 限制的 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP)。它是同一个集成，由同一套代码构建，访问密钥、权限、护栏和审批都完全相同。

## Pro 新增的内容

- 整体或逐个键地更改 configuration.yaml 及其包含的 YAML 文件，并为自定义卡片、主题和模板创建和替换文本文件。大多数更改可以从“变更”还原。
- 通过 Device Builder 更改 ESPHome 设备文件：编辑、创建、还原、归档和重命名这些文件，添加组件和自动化，并将值存储到 ESPHome 的 secrets.yaml 中。机密的值由您在批准时输入，绝不会由智能体输入。
- 更改 configuration.yaml 所包含文件中的自动化、脚本和场景。
- 更改家的位置、时区、国家/地区、货币、语言和单位制。每项更改都会等待您的批准。
- 为需要编辑 YAML 的发现提供更多健康检查修复，例如将记录过于频繁的实体从记录器中排除、移除受信任网络，或将密码移到 secrets.yaml 中。
- 从 Marketplace 按已安装的版本重新安装集成，以修复缺失或损坏的文件。每次重新安装都会等待您的批准。
- 在页面隐藏时让 Agent Chat 的回复继续运行。
- 为您允许读取的访问密钥捕获所有集成的调试日志。

## 安装

Pro 会取代 Marketplace 发行版，两者不能同时安装。只有在您删除 Phoenix MCP 集成之后，Marketplace 才会卸载它。通常，删除集成会移除您的访问密钥、AI 提供商账户和许多设置。第 1 步会将它们保留一天，供 Pro 继续使用。

如果您尚未安装 Marketplace 发行版，请直接从第 4 步开始。

1. 在 Phoenix 面板中打开 设置 > 安全，选择**保留设置**，然后输入 `KEEP` 以确认。
2. 在 设置 > 设备与服务 中删除 Phoenix MCP 集成。如果 Home Assistant 询问是否同时卸载它，请选择**卸载**，并跳过第 3 步。
3. 在 Marketplace 中打开 Phoenix MCP 并将其卸载。
4. 在 Marketplace 中打开**从链接添加**，将 `https://github.com/leecaochang/Phoenix-MCP-Pro` 输入到 **GitHub 链接**中，然后选择**添加**。
5. 安装 Phoenix MCP Pro，然后重新启动 Home Assistant。
6. 在 设置 > 设备与服务 中添加 Phoenix MCP。

Phoenix 面板中的 设置 > 常规 > 关于 会显示当前运行的发行版。

如需切换回来，请再次选择**保留设置**并删除集成。在 Marketplace 中卸载 Phoenix MCP Pro，然后安装 Phoenix MCP。接着重新启动 Home Assistant 并添加集成。

## 版本

Pro 与 Phoenix MCP 同时发布，并使用相同的版本号。仅 Pro 需要的修复会增加第四个数字，例如 3.0.0.1。

## 文档与问题

面板中的指南涵盖两个发行版；需要 Pro 的章节标有 PRO。Pro 自有工具的问题请在此处报告，其他问题请在 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) 报告。
