# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | **Deutsch** | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro ist [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) ohne die Einschränkungen des Marketplace von Home Assistant. Es ist dieselbe Integration, aus demselben Code gebaut, mit denselben Zugriffsschlüsseln, Berechtigungen, Leitplanken und Genehmigungen.

## Was Pro ergänzt

- Ändere configuration.yaml und die YAML-Dateien, die sie einbindet, als Ganzes oder Schlüssel für Schlüssel, und erstelle und ersetze Textdateien für eigene Karten, Designs und Templates. Die meisten Änderungen lassen sich im Fenster Änderungen wiederherstellen.
- Ändere ESPHome-Gerätedateien über den Device Builder: Bearbeite, erstelle, archiviere und benenne sie um oder stelle sie wieder her, füge Komponenten und Automationen hinzu und speichere Werte in der secrets.yaml von ESPHome. Den Wert eines Geheimnisses gibst du beim Genehmigen selbst ein, niemals der Agent.
- Ändere Automationen, Skripte und Szenen in Dateien, die configuration.yaml einbindet.
- Ändere den Standort deines Zuhauses, die Zeitzone, das Land, die Währung, die Sprache und das Einheitensystem. Jede Änderung wartet auf deine Genehmigung.
- Weitere Reparaturen im Gesundheitscheck für Befunde, die eine YAML-Änderung brauchen, etwa eine Entität mit sehr vielen Aufzeichnungen vom Recorder ausschließen, vertrauenswürdige Netzwerke entfernen oder ein Passwort in die secrets.yaml verschieben.
- Installiere eine Integration aus dem Marketplace in ihrer installierten Version neu, um fehlende oder beschädigte Dateien zu reparieren. Jede Neuinstallation wartet auf deine Genehmigung.
- Lass eine Antwort von Agent Chat weiterlaufen, während ihre Seite ausgeblendet ist.
- Erfasse Debug-Protokolle aller Integrationen, für die Zugriffsschlüssel, denen du das Lesen erlaubst.

## Installation

Pro ersetzt die Marketplace-Ausgabe; beide lassen sich nicht nebeneinander installieren. Der Marketplace deinstalliert Phoenix MCP erst, nachdem du die Integration gelöscht hast. Beim Löschen der Integration werden deine Zugriffsschlüssel widerrufen und deine KI-Anbieterkonten entfernt. Außerdem werden die Einstellungen für Gesundheitscheck, Sprachagent, Assist, KI-Tasks und Entscheidungsanbieter gelöscht. Leitplanken, andere Einstellungen, Protokolle und der Änderungsverlauf bleiben erhalten, und Pro übernimmt sie.

Wenn du die Marketplace-Ausgabe nicht installiert hast, fang mit Schritt 3 an.

1. Lösche unter Einstellungen > Geräte & Dienste die Integration Phoenix MCP.
2. Öffne im Marketplace Phoenix MCP und deinstalliere es.
3. Öffne im Marketplace **Über Link hinzufügen**, gib `https://github.com/leecaochang/Phoenix-MCP-Pro` als **GitHub-Link** ein und wähle **Hinzufügen**.
4. Installiere Phoenix MCP Pro und starte Home Assistant anschließend neu.
5. Füge unter Einstellungen > Geräte & Dienste Phoenix MCP hinzu. Füge dann deine KI-Anbieterkonten wieder hinzu und erstelle für jede App einen neuen Zugriffsschlüssel.

Einstellungen > Allgemein > Über im Phoenix-Panel zeigt, welche Ausgabe läuft.

Um zurückzuwechseln, lösche die Integration, deinstalliere Phoenix MCP Pro im Marketplace und installiere Phoenix MCP. Starte danach Home Assistant neu, füge die Integration hinzu und richte deine Konten und Schlüssel neu ein.

## Versionen

Pro erscheint zusammen mit Phoenix MCP und trägt dieselbe Version. Eine Korrektur, die nur Pro braucht, fügt eine vierte Zahl an, etwa 3.0.0.1.

## Dokumentation und Probleme

Der Leitfaden im Panel dokumentiert beide Ausgaben; Abschnitte, die Pro brauchen, sind mit PRO gekennzeichnet. Melde Probleme mit den eigenen Tools von Pro hier und alles andere bei [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
