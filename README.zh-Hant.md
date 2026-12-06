# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | **繁體中文** | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro 是不受 Home Assistant Marketplace 限制的 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP)。它是同一個整合，由同一套程式碼建置，存取金鑰、權限、MESA 規則和核准都完全相同。Pro 加入了 Marketplace 不允許的工具，例如編輯 YAML 和檔案。

每個 Pro 工具都由各自的能力控制。在您變更之前，該能力是拒絕存取；但如果金鑰的角色包含該能力，它會從確認開始。

## Pro 新增的內容

- 整體或逐一鍵值地變更 configuration.yaml 及其包含的 YAML 檔案，並為自訂卡片、主題和範本建立和取代文字檔案。每項變更都可以在「變更」中還原。
- 透過 Device Builder 變更 ESPHome 裝置檔案：編輯、建立、還原、封存和重新命名這些檔案，新增元件和自動化，並將值儲存到 ESPHome 的 secrets.yaml 中。機密的值由您在核准時輸入，絕不會由智慧體輸入。
- 變更 configuration.yaml 所包含檔案中的自動化、腳本和場景。
- 變更住家位置、時區、國家/地區、貨幣、語言和單位系統。每項變更都會等待您的核准。
- 為需要編輯 YAML 的發現提供更多健康檢查修復項，例如將記錄過於頻繁的實體從記錄器中排除、移除受信任網路，或將密碼移到 secrets.yaml 中。
- 在頁面隱藏時讓 Agent Chat 的回覆繼續執行。
- 為您允許讀取的存取金鑰擷取所有整合的偵錯日誌。

## 安裝

Pro 會取代 Marketplace 發行版，兩者不能同時安裝。您的存取金鑰、設定和歷史記錄都會保留，因為 Home Assistant 將它們與整合的檔案分開儲存。

1. 在 Marketplace 中開啟 Phoenix MCP 並將其解除安裝。不要刪除 設定 > 裝置與服務 中的 Phoenix MCP 整合。
2. 在 Marketplace 中開啟**從連結新增**，將 `https://github.com/leecaochang/Phoenix-MCP-Pro` 輸入到 **GitHub 連結**中，然後選擇**增加**。如果 Marketplace 詢問類型，請選擇**整合**。新增需要連接 GitHub；選擇**增加**時，Home Assistant 會請您連接。
3. 安裝 Phoenix MCP Pro，然後重新啟動 Home Assistant。

Phoenix 面板中的 設定 > 一般 > 關於 會顯示目前執行的發行版。如果您沒有先解除安裝 Phoenix MCP 就安裝了 Pro，Pro 會在 Home Assistant 中提出一個修復項：Marketplace 仍然列出 Marketplace 發行版，因此它的下一次更新會取代 Pro。

如需切換回來，請在 Marketplace 中解除安裝 Phoenix MCP Pro，然後重新安裝 Phoenix MCP。對 Pro 能力的授權會被移除。如果您再次切換到 Pro，仍在使用包含這些能力的角色的金鑰會以確認重新取得它們，其餘的從拒絕存取開始。

## 版本

Pro 與 Phoenix MCP 同時發布，並使用相同的版本號。僅 Pro 需要的修正會增加第四位數字，例如 2.4.0.1。

## 文件與問題

面板中的指南涵蓋兩個發行版；需要 Pro 的頁面和章節標有 PRO。Pro 自有工具的問題請在此處回報，其他問題請在 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) 回報。
