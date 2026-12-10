# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | **日本語** | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro は、Home Assistant のマーケットプレイスの制限を受けない [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) です。同じコードからビルドされた同じ統合で、アクセスキー、権限、ガードレール、承認もすべて同じです。

## Pro で追加されるもの

- configuration.yaml とそこに含まれる YAML ファイルを、全体またはキー単位で変更し、カスタムカード、テーマ、テンプレート用のテキストファイルを作成、置き換えできます。すべての変更は変更履歴から復元できます。
- Device Builder を通じて ESPHome デバイスファイルを変更できます。編集、作成、復元、アーカイブ、名前の変更、コンポーネントやオートメーションの追加、ESPHome の secrets.yaml への値の保存が可能です。シークレットの値は承認時にあなたが入力し、エージェントが入力することはありません。
- configuration.yaml が読み込むファイル内のオートメーション、スクリプト、シーンを変更できます。
- 自宅の位置、タイムゾーン、国、通貨、言語、単位系を変更できます。すべての変更はあなたの承認を待ちます。
- YAML の編集が必要な検出結果に対する、ヘルスチェックの追加の修復。たとえば、記録量の多いエンティティをレコーダーから除外する、信頼済みネットワークを削除する、パスワードを secrets.yaml に移す、などです。
- ページが非表示の間も Agent Chat の応答を続行できます。
- 読み取りを許可したアクセスキーに対して、すべての統合のデバッグログを取得できます。

## インストール

Pro はマーケットプレイスのエディションを置き換えるため、両方を同時にインストールすることはできません。マーケットプレイスで Phoenix MCP をアンインストールできるのは、その統合を削除した後だけです。統合を削除すると、アクセスキーは失効し、AI プロバイダーのアカウントは削除されます。ガードレール、設定、ログ、変更履歴は残り、Pro がそのまま引き継ぎます。

1. 設定 > デバイスとサービス で Phoenix MCP の統合を削除します。
2. マーケットプレイスで Phoenix MCP を開き、アンインストールします。
3. マーケットプレイスで**リンクから追加**を開き、**GitHubリンク**に `https://github.com/leecaochang/Phoenix-MCP-Pro` を入力して**追加**を選択します。種類を尋ねられたら**統合**を選びます。追加には GitHub との接続が必要で、**追加**を選択すると Home Assistant が接続を求めます。
4. Phoenix MCP Pro をインストールし、Home Assistant を再起動します。
5. 設定 > デバイスとサービス で Phoenix MCP を追加します。その後、AI プロバイダーのアカウントをもう一度追加し、アプリごとに新しいアクセスキーを作成します。

Phoenix パネルの 設定 > 一般 > 概要 で、実行中のエディションを確認できます。

元に戻すには、統合を削除し、マーケットプレイスで Phoenix MCP Pro をアンインストールして、Phoenix MCP をインストールします。その後 Home Assistant を再起動し、統合を追加して、アカウントとキーを設定し直します。

## バージョン

Pro は Phoenix MCP と同時にリリースされ、同じバージョンになります。

## ドキュメントと問題の報告

パネル内のガイドは両方のエディションを説明しており、Pro が必要なセクションには PRO と表示されます。Pro 独自のツールに関する問題はこちらで、それ以外は [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) で報告してください。
