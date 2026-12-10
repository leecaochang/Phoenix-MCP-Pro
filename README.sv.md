# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | **Svenska** | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro är [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) utan begränsningarna i Marknadsplatsen för Home Assistant. Det är samma integration, byggd från samma kod, med samma åtkomstnycklar, behörigheter, skyddsräcken och godkännanden.

## Det här lägger Pro till

- Ändra configuration.yaml och de YAML-filer den inkluderar, i sin helhet eller en nyckel i taget, och skapa och ersätt textfiler för anpassade kort, teman och mallar. Varje ändring kan återställas från Ändringar.
- Ändra ESPHome-enhetsfiler via Device Builder: redigera, skapa, återställ, arkivera och byt namn på dem, lägg till komponenter och automatiseringar och spara värden i ESPHomes secrets.yaml. Värdet för en hemlighet skriver du själv när du godkänner, aldrig agenten.
- Ändra automatiseringar, skript och scener i filer som configuration.yaml inkluderar.
- Ändra hemmets plats, tidszon, land, valuta, språk och enhetssystem. Varje ändring väntar på ditt godkännande.
- Fler reparationer i Hälsokontroll för fynd som kräver en YAML-ändring, till exempel att undanta en entitet som spelar in väldigt mycket från recordern, ta bort betrodda nätverk eller flytta ett lösenord till secrets.yaml.
- Låt ett svar i Agent Chat fortsätta medan sidan är dold.
- Samla in felsökningsloggar från alla integrationer, för de åtkomstnycklar som du låter läsa dem.

## Installation

Pro ersätter Marknadsplatsens utgåva; de två kan inte installeras sida vid sida. Marknadsplatsen avinstallerar Phoenix MCP först när du har tagit bort dess integration. När du tar bort integrationen återkallas dina åtkomstnycklar och dina konton hos AI-leverantörer tas bort. Skyddsräcken, inställningar, loggar och ändringshistorik finns kvar, och Pro tar över dem.

1. Ta bort integrationen Phoenix MCP under Inställningar > Enheter och tjänster.
2. Öppna Phoenix MCP i Marknadsplatsen och avinstallera det.
3. Öppna **Lägg till från länk** i Marknadsplatsen, ange `https://github.com/leecaochang/Phoenix-MCP-Pro` som **GitHub länk** och välj **Lägg till**. Om Marknadsplatsen frågar efter typen väljer du **Integration**. Att lägga till kräver en GitHub-anslutning, som Home Assistant ber om när du väljer **Lägg till**.
4. Installera Phoenix MCP Pro och starta sedan om Home Assistant.
5. Lägg till Phoenix MCP under Inställningar > Enheter och tjänster. Lägg sedan till dina konton hos AI-leverantörer igen och skapa en ny åtkomstnyckel för varje app.

Inställningar > Allmänt > Om i Phoenix-panelen visar vilken utgåva som körs.

För att gå tillbaka tar du bort integrationen, avinstallerar Phoenix MCP Pro i Marknadsplatsen och installerar Phoenix MCP. Starta sedan om Home Assistant, lägg till integrationen och konfigurera dina konton och nycklar igen.

## Versioner

Pro släpps tillsammans med Phoenix MCP och har samma version.

## Dokumentation och problem

Guiden i panelen beskriver båda utgåvorna; avsnitt som kräver Pro är märkta PRO. Rapportera problem med Pros egna verktyg här, och allt annat i [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
