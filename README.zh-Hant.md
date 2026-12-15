# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | **繁體中文** | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro 是不受 Home Assistant Marketplace 限制的 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP)。它是同一個整合，由同一套程式碼建置，存取金鑰、權限、護欄和核准都完全相同。

## Pro 新增的內容

- 整體或逐一鍵值地變更 configuration.yaml 及其包含的 YAML 檔案，並為自訂卡片、主題和模板建立和取代文字檔案。大多數變更可以從「變更」還原。
- 透過 Device Builder 變更 ESPHome 裝置檔案：編輯、建立、還原、封存和重新命名這些檔案，新增元件和自動化，並將值儲存到 ESPHome 的 secrets.yaml 中。機密的值由您在核准時輸入，絕不會由智慧體輸入。
- 變更 configuration.yaml 所包含檔案中的自動化、腳本和場景。
- 變更住家位置、時區、國家/地區、貨幣、語言和單位系統。每項變更都會等待您的核准。
- 為需要編輯 YAML 的發現提供更多健康檢查修復，例如將記錄過於頻繁的實體從記錄器中排除、移除受信任網路，或將密碼移到 secrets.yaml 中。
- 從 Marketplace 按已安裝的版本重新安裝整合，以修復缺少或損壞的檔案。每次重新安裝都會等待您的核准。
- 在頁面隱藏時讓 Agent Chat 的回覆繼續執行。
- 為您允許讀取的存取金鑰擷取所有整合的偵錯日誌。

## 安裝

Pro 會取代 Marketplace 發行版，兩者不能同時安裝。只有在您刪除 Phoenix MCP 整合之後，Marketplace 才會解除安裝它。通常，刪除整合會移除您的存取金鑰、AI 提供者帳戶和許多設定。第 1 步會將它們保留一天，供 Pro 繼續使用。

如果您尚未安裝 Marketplace 發行版，請直接從第 4 步開始。

1. 在 Phoenix 面板中開啟 設定 > 安全，選擇**保留設定**，然後輸入 `KEEP` 以確認。
2. 在 設定 > 裝置與服務 中刪除 Phoenix MCP 整合。如果 Home Assistant 詢問是否也要解除安裝，請選擇**移除**，並略過第 3 步。
3. 在 Marketplace 中開啟 Phoenix MCP 並將其解除安裝。
4. 在 Marketplace 中開啟**從連結新增**，將 `https://github.com/leecaochang/Phoenix-MCP-Pro` 輸入到 **GitHub 連結**中，然後選擇**增加**。
5. 安裝 Phoenix MCP Pro，然後重新啟動 Home Assistant。
6. 在 設定 > 裝置與服務 中新增 Phoenix MCP。

Phoenix 面板中的 設定 > 一般 > 關於 會顯示目前執行的發行版。

如需切換回來，請再次選擇**保留設定**並刪除整合。在 Marketplace 中解除安裝 Phoenix MCP Pro，然後安裝 Phoenix MCP。接著重新啟動 Home Assistant 並新增整合。

## 版本

Pro 與 Phoenix MCP 同時發布，並使用相同的版本號。僅 Pro 需要的修復會增加第四個數字，例如 3.0.0.1。

## 文件與問題

面板中的指南涵蓋兩個發行版；需要 Pro 的章節標有 PRO。Pro 自有工具的問題請在此處回報，其他問題請在 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) 回報。
