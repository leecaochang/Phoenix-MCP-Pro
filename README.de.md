# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | **Deutsch** | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro ist [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) ohne die Einschränkungen des Marketplace von Home Assistant. Es ist dieselbe Integration, aus demselben Code gebaut, mit denselben Zugriffsschlüsseln, Berechtigungen, Leitplanken und Genehmigungen.

## Was Pro ergänzt

- Ändere configuration.yaml und die YAML-Dateien, die sie einbindet, als Ganzes oder Schlüssel für Schlüssel, und erstelle und ersetze Textdateien für eigene Karten, Themes und Vorlagen. Jede Änderung lässt sich im Fenster Änderungen wiederherstellen.
- Ändere ESPHome-Gerätedateien über den Device Builder: Bearbeite, erstelle, archiviere und benenne sie um oder stelle sie wieder her, füge Komponenten und Automatisierungen hinzu und speichere Werte in der secrets.yaml von ESPHome. Den Wert eines Geheimnisses gibst du beim Genehmigen selbst ein, niemals der Agent.
- Ändere Automatisierungen, Skripte und Szenen in Dateien, die configuration.yaml einbindet.
- Ändere den Standort deines Zuhauses, die Zeitzone, das Land, die Währung, die Sprache und das Einheitensystem. Jede Änderung wartet auf deine Genehmigung.
- Weitere Reparaturen im Gesundheitscheck für Befunde, die eine YAML-Änderung brauchen, etwa eine Entität mit sehr vielen Aufzeichnungen vom Recorder ausschließen, vertrauenswürdige Netzwerke entfernen oder ein Passwort in die secrets.yaml verschieben.
- Lass eine Antwort von Agent Chat weiterlaufen, während ihre Seite ausgeblendet ist.
- Erfasse Debug-Protokolle aller Integrationen, für die Zugriffsschlüssel, denen du das Lesen erlaubst.

## Installation

Pro ersetzt die Marketplace-Ausgabe; beide lassen sich nicht nebeneinander installieren. Deine Zugriffsschlüssel, Einstellungen und dein Verlauf bleiben erhalten, weil Home Assistant sie getrennt von den Dateien der Integration speichert.

1. Öffne im Marketplace Phoenix MCP und deinstalliere es. Lösche die Integration Phoenix MCP unter Einstellungen > Geräte & Dienste nicht.
2. Öffne im Marketplace **Über Link hinzufügen**, gib `https://github.com/leecaochang/Phoenix-MCP-Pro` als **GitHub-Link** ein und wähle **Hinzufügen**. Wenn der Marketplace nach dem Typ fragt, wähle **Integration**. Zum Hinzufügen brauchst du eine GitHub-Verbindung, nach der Home Assistant fragt, wenn du **Hinzufügen** wählst.
3. Installiere Phoenix MCP Pro und starte Home Assistant anschließend neu.

Einstellungen > Allgemein > Über im Phoenix-Bedienfeld zeigt, welche Ausgabe läuft. Wenn du Pro installierst, ohne zuerst Phoenix MCP zu deinstallieren, meldet Pro eine Reparatur in Home Assistant: Der Marketplace führt weiterhin die Marketplace-Ausgabe, deshalb würde ihr nächstes Update Pro ersetzen.

Um zurückzuwechseln, deinstalliere Phoenix MCP Pro im Marketplace und installiere Phoenix MCP erneut. Alle Fähigkeiten von Pro werden entfernt. Wenn du zu Pro zurückkehrst, erhalten Schlüssel, die noch eine Persona verwenden, die sie enthält, sie auf Bestätigen zurück, und die übrigen stehen auf Verweigern.

## Versionen

Pro erscheint zusammen mit Phoenix MCP und trägt dieselbe Version.

## Dokumentation und Probleme

Der Leitfaden im Bedienfeld dokumentiert beide Ausgaben; Abschnitte, die Pro brauchen, sind mit PRO gekennzeichnet. Melde Probleme mit den eigenen Tools von Pro hier und alles andere bei [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
