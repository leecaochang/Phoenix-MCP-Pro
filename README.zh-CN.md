# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | **简体中文** | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro 是不受 Home Assistant 市场限制的 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP)。它是同一个集成，由同一套代码构建，访问密钥、权限、MESA 规则和审批都完全相同。Pro 加入了市场不允许的工具，例如编辑 YAML 和文件。

每个 Pro 工具都由各自的能力控制。在您更改之前，该能力是拒绝访问；但如果密钥的角色包含该能力，它会从确认开始。

## Pro 新增的内容

- 整体或逐个键地更改 configuration.yaml 及其包含的 YAML 文件，并为自定义卡片、主题和模板创建和替换文本文件。每项更改都可以在“变更”中恢复。
- 通过 Device Builder 更改 ESPHome 设备文件：编辑、创建、恢复、归档和重命名这些文件，添加组件和自动化，并将值存储到 ESPHome 的 secrets.yaml 中。机密的值由您在批准时输入，绝不会由智能体输入。
- 更改 configuration.yaml 所包含文件中的自动化、脚本和场景。
- 更改家的位置、时区、国家/地区、货币、语言和单位制。每项更改都会等待您的批准。
- 为需要编辑 YAML 的发现提供更多健康检查修复项，例如将记录过于频繁的实体从记录器中排除、移除受信任网络，或将密码移到 secrets.yaml 中。
- 在页面隐藏时让 Agent Chat 的回复继续运行。
- 为您允许读取的访问密钥捕获所有集成的调试日志。

## 安装

Pro 会取代市场发行版，两者不能同时安装。您的访问密钥、设置和历史记录都会保留，因为 Home Assistant 将它们与集成的文件分开存储。

1. 在市场中打开 Phoenix MCP 并将其卸载。不要删除 设置 > 设备与服务 中的 Phoenix MCP 集成。
2. 在市场中打开**从链接添加**，将 `https://github.com/leecaochang/Phoenix-MCP-Pro` 输入到 **GitHub 链接**中，然后选择**添加**。如果市场询问类型，请选择**集成**。添加需要连接 GitHub；选择**添加**时，Home Assistant 会请您连接。
3. 安装 Phoenix MCP Pro，然后重新启动 Home Assistant。

Phoenix 面板中的 设置 > 常规 > 关于 会显示当前运行的发行版。如果您没有先卸载 Phoenix MCP 就安装了 Pro，Pro 会在 Home Assistant 中提出一个修复项：市场仍然列出市场发行版，因此它的下一次更新会取代 Pro。

如需切换回来，请在市场中卸载 Phoenix MCP Pro，然后重新安装 Phoenix MCP。对 Pro 能力的授权会被删除。如果您再次切换到 Pro，仍在使用包含这些能力的角色的密钥会以确认重新获得它们，其余的从拒绝访问开始。

## 版本

Pro 与 Phoenix MCP 同时发布，并使用相同的版本号。仅 Pro 需要的修复会增加第四位数字，例如 2.4.0.1。

## 文档与问题

面板中的指南涵盖两个发行版；需要 Pro 的页面和章节标有 PRO。Pro 自有工具的问题请在此处报告，其他问题请在 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) 报告。
