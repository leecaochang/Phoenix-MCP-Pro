# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | **日本語** | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro は、Home Assistant のマーケットプレイスの制限を受けない [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) です。同じコードからビルドされた同じ統合で、アクセスキー、権限、MESA ルール、承認もすべて同じです。Pro は、YAML やファイルの編集など、マーケットプレイスでは許可されないツールを追加します。

Pro の各ツールにはそれぞれ専用の機能があります。設定を変更するまでアクセス拒否ですが、その機能を含むペルソナのキーでは確認から始まります。

## Pro で追加されるもの

- configuration.yaml とそこに含まれる YAML ファイルを、全体またはキー単位で変更し、カスタムカード、テーマ、テンプレート用のテキストファイルを作成、置き換えできます。すべての変更は変更履歴から復元できます。
- Device Builder を通じて ESPHome デバイスファイルを変更できます。編集、作成、復元、アーカイブ、名前の変更、コンポーネントやオートメーションの追加、ESPHome の secrets.yaml への値の保存が可能です。シークレットの値は承認時にあなたが入力し、エージェントが入力することはありません。
- configuration.yaml が読み込むファイル内のオートメーション、スクリプト、シーンを変更できます。
- 自宅の位置、タイムゾーン、国、通貨、言語、単位系を変更できます。すべての変更はあなたの承認を待ちます。
- YAML の編集が必要な検出結果に対する、ヘルスチェックの追加の修復。たとえば、記録量の多いエンティティをレコーダーから除外する、信頼済みネットワークを削除する、パスワードを secrets.yaml に移す、などです。
- ページが非表示の間も Agent Chat の応答を続行できます。
- 読み取りを許可したアクセスキーに対して、すべての統合のデバッグログを取得できます。

## インストール

Pro はマーケットプレイスのエディションを置き換えるため、両方を同時にインストールすることはできません。アクセスキー、設定、履歴は、Home Assistant が統合のファイルとは別に保存しているため、そのまま残ります。

1. マーケットプレイスで Phoenix MCP を開き、アンインストールします。設定 > デバイスとサービス にある Phoenix MCP の統合は削除しないでください。
2. マーケットプレイスで**リンクから追加**を開き、**GitHubリンク**に `https://github.com/leecaochang/Phoenix-MCP-Pro` を入力して**追加**を選択します。種類を尋ねられたら**統合**を選びます。追加には GitHub との接続が必要で、**追加**を選択すると Home Assistant が接続を求めます。
3. Phoenix MCP Pro をインストールし、Home Assistant を再起動します。

Phoenix パネルの 設定 > 一般 > 概要 で、実行中のエディションを確認できます。先に Phoenix MCP をアンインストールせずに Pro をインストールすると、Pro は Home Assistant に修復項目を表示します。マーケットプレイスにはマーケットプレイスのエディションが引き続き表示されており、その次回の更新で Pro が置き換えられてしまうためです。

元に戻すには、マーケットプレイスで Phoenix MCP Pro をアンインストールし、Phoenix MCP を再度インストールします。Pro の機能への許可は削除されます。再び Pro に戻ると、それらの機能を含むペルソナのままのキーは確認で取り戻し、それ以外はアクセス拒否から始まります。

## バージョン

Pro は Phoenix MCP と同時にリリースされ、同じバージョンになります。Pro だけに必要な修正では、2.4.0.1 のように四つ目の数字が付きます。

## ドキュメントと問題の報告

パネル内のガイドは両方のエディションを説明しており、Pro が必要なページやセクションには PRO と表示されます。Pro 独自のツールに関する問題はこちらで、それ以外は [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) で報告してください。
