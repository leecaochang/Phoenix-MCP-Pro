# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | **Svenska** | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro är [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) utan begränsningarna i Marketplace för Home Assistant. Det är samma integration, byggd från samma kod, med samma åtkomstnycklar, behörigheter, skyddsräcken och godkännanden.

## Det här lägger Pro till

- Ändra configuration.yaml och de YAML-filer den inkluderar, i sin helhet eller en nyckel i taget, och skapa och ersätt textfiler för anpassade kort, teman och mallar. De flesta ändringar kan återställas från Ändringar.
- Ändra ESPHome-enhetsfiler via Device Builder: redigera, skapa, återställ, arkivera och byt namn på dem, lägg till komponenter och automatiseringar och spara värden i ESPHomes secrets.yaml. Värdet för en hemlighet skriver du själv när du godkänner, aldrig agenten.
- Ändra automatiseringar, skript och scener i filer som configuration.yaml inkluderar.
- Ändra hemmets plats, tidszon, land, valuta, språk och enhetssystem. Varje ändring väntar på ditt godkännande.
- Fler korrigeringar i Hälsokontroll för fynd som kräver en YAML-ändring, till exempel att undanta en entitet som uppdateras väldigt ofta från Recorder, ta bort betrodda nätverk eller flytta ett lösenord till secrets.yaml.
- Installera om en integration från Marketplace i dess installerade version för att reparera saknade eller skadade filer. Varje ominstallation väntar på ditt godkännande.
- Låt ett svar i Agent Chat fortsätta medan sidan är dold.
- Samla in felsökningsloggar från alla integrationer, för de åtkomstnycklar som du låter läsa dem.

## Installation

Pro ersätter Marketplace-utgåvan; de två kan inte installeras sida vid sida. Marketplace avinstallerar Phoenix MCP först när du har raderat dess integration. Raderingen tar normalt bort dina åtkomstnycklar, AI-leverantörskonton och många inställningar. Steg 1 behåller dem i ett dygn, och Pro tar över dem.

Om du inte har installerat Marketplace-utgåvan går du direkt till steg 4.

1. Öppna Inställningar > Säkerhet i Phoenix-panelen, välj **Behåll inställningar** och skriv `KEEP` för att bekräfta.
2. Radera integrationen Phoenix MCP under Inställningar > Enheter och tjänster. Om Home Assistant frågar om det också ska avinstalleras väljer du **Avinstallera** och hoppar över steg 3.
3. Öppna Phoenix MCP i Marketplace och avinstallera det.
4. Öppna **Lägg till från länk** i Marketplace, ange `https://github.com/leecaochang/Phoenix-MCP-Pro` som **GitHub länk** och välj **Lägg till**.
5. Installera Phoenix MCP Pro och starta sedan om Home Assistant.
6. Lägg till Phoenix MCP under Inställningar > Enheter och tjänster.

Inställningar > Allmänt > Om i Phoenix-panelen visar vilken utgåva som körs.

För att gå tillbaka väljer du **Behåll inställningar** igen och raderar integrationen. Avinstallera Phoenix MCP Pro i Marketplace och installera Phoenix MCP. Starta sedan om Home Assistant och lägg till integrationen.

## Versioner

Pro släpps tillsammans med Phoenix MCP och har samma version. En korrigering som bara Pro behöver lägger till ett fjärde tal, till exempel 3.0.0.1.

## Dokumentation och problem

Guiden i panelen beskriver båda utgåvorna; avsnitt som kräver Pro är märkta PRO. Rapportera problem med Pros egna verktyg här, och allt annat i [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
