# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | **日本語** | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro は、Home Assistant の Marketplace の制限を受けない [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) です。同じコードからビルドされた同じ統合で、アクセスキー、権限、ガードレール、承認もすべて同じです。

## Pro で追加されるもの

- configuration.yaml とそこに含まれる YAML ファイルを、全体またはキー単位で変更し、カスタムカード、テーマ、テンプレート用のテキストファイルを作成、置き換えできます。ほとんどの変更は変更履歴から復元できます。
- Device Builder を通じて ESPHome デバイスファイルを変更できます。編集、作成、復元、アーカイブ、名前の変更、コンポーネントやオートメーションの追加、ESPHome の secrets.yaml への値の保存が可能です。シークレットの値は承認時にあなたが入力し、エージェントが入力することはありません。
- configuration.yaml が読み込むファイル内のオートメーション、スクリプト、シーンを変更できます。
- 自宅の位置、タイムゾーン、国、通貨、言語、単位系を変更できます。すべての変更はあなたの承認を待ちます。
- YAML の編集が必要な検出結果に対する、ヘルスチェックの追加の修復。たとえば、記録量の多いエンティティをレコーダーから除外する、信頼済みネットワークを削除する、パスワードを secrets.yaml に移す、などです。
- Marketplace から、インストール済みのバージョンの統合を再インストールし、欠けているファイルや破損したファイルを修復できます。再インストールは毎回あなたの承認を待ちます。
- ページが非表示の間も Agent Chat の応答を続行できます。
- 読み取りを許可したアクセスキーに対して、すべての統合のデバッグログを取得できます。

## インストール

Pro は Marketplace エディションを置き換えるため、両方を同時にインストールすることはできません。Marketplace で Phoenix MCP をアンインストールできるのは、その統合を削除した後だけです。通常、統合を削除すると、アクセスキー、AI プロバイダーアカウント、多くの設定が消去されます。手順 1 を行うと一日保持され、Pro がそのまま引き継ぎます。

Marketplace エディションをインストールしていない場合は、手順 4 に進んでください。

1. Phoenix パネルで 設定 > 安全性 を開き、**設定を保持**を選択し、`KEEP` と入力して確認します。
2. 設定 > デバイスとサービス で Phoenix MCP の統合を削除します。アンインストールもするかどうかを Home Assistant に尋ねられたら、**アンインストール**を選択し、手順 3 を省略します。
3. Marketplace で Phoenix MCP を開き、アンインストールします。
4. Marketplace で**リンクから追加**を開き、**GitHubリンク**に `https://github.com/leecaochang/Phoenix-MCP-Pro` を入力して**追加**を選択します。
5. Phoenix MCP Pro をインストールし、Home Assistant を再起動します。
6. 設定 > デバイスとサービス で Phoenix MCP を追加します。

Phoenix パネルの 設定 > 一般 > 概要 で、実行中のエディションを確認できます。

元に戻すには、もう一度**設定を保持**を選択して統合を削除します。Marketplace で Phoenix MCP Pro をアンインストールし、Phoenix MCP をインストールします。その後 Home Assistant を再起動し、統合を追加します。

## バージョン

Pro は Phoenix MCP と同時にリリースされ、同じバージョンになります。Pro だけに必要な修正では、3.0.0.1 のように四つ目の番号が付きます。

## ドキュメントと問題の報告

パネル内のガイドは両方のエディションを説明しており、Pro が必要なセクションには PRO と表示されます。Pro 独自のツールに関する問題はこちらで、それ以外は [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) で報告してください。
