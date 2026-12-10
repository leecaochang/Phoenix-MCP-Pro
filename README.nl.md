# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | **Nederlands** | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro is [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) zonder de beperkingen van de Marktplaats van Home Assistant. Het is dezelfde integratie, gebouwd uit dezelfde code, met dezelfde toegangssleutels, machtigingen, vangrails en goedkeuringen.

## Wat Pro toevoegt

- Wijzig configuration.yaml en de YAML-bestanden die het insluit, in zijn geheel of één sleutel tegelijk, en maak en vervang tekstbestanden voor aangepaste kaarten, thema's en sjablonen. Elke wijziging kan worden hersteld vanuit Wijzigingen.
- Wijzig ESPHome-apparaatbestanden via de Device Builder: bewerk, maak, herstel, archiveer en hernoem ze, voeg componenten en automatiseringen toe en sla waarden op in de secrets.yaml van ESPHome. De waarde van een geheim typ je zelf wanneer je goedkeurt, nooit de agent.
- Wijzig automatiseringen, scripts en scènes in bestanden die configuration.yaml insluit.
- Wijzig de locatie van je huis, de tijdzone, het land, de valuta, de taal en het eenhedenstelsel. Elke wijziging wacht op je goedkeuring.
- Meer reparaties in Gezondheid voor bevindingen die een YAML-wijziging nodig hebben, zoals een entiteit die erg veel opneemt uitsluiten van de recorder, vertrouwde netwerken verwijderen of een wachtwoord naar secrets.yaml verplaatsen.
- Laat een antwoord van Agent Chat doorlopen terwijl de pagina verborgen is.
- Leg debuglogboeken van elke integratie vast, voor de toegangssleutels die je ze laat lezen.

## Installeren

Pro vervangt de Marktplaats-editie; de twee kunnen niet naast elkaar worden geïnstalleerd. De Marktplaats de-installeert Phoenix MCP pas nadat je de integratie hebt verwijderd. Als je de integratie verwijdert, worden je toegangssleutels ingetrokken en je AI-provideraccounts verwijderd. Vangrails, instellingen, logboeken en wijzigingsgeschiedenis blijven behouden, en Pro neemt ze over.

1. Verwijder onder Instellingen > Apparaten en services de integratie Phoenix MCP.
2. Open Phoenix MCP in de Marktplaats en de-installeer het.
3. Open in de Marktplaats **Via link toevoegen**, vul `https://github.com/leecaochang/Phoenix-MCP-Pro` in als **GitHub-link** en selecteer **Toevoegen**. Als de Marktplaats om het type vraagt, kies dan **Integratie**. Toevoegen vereist een GitHub-koppeling, waar Home Assistant om vraagt wanneer je **Toevoegen** selecteert.
4. Installeer Phoenix MCP Pro en herstart daarna Home Assistant.
5. Voeg onder Instellingen > Apparaten en services Phoenix MCP toe. Voeg daarna je AI-provideraccounts opnieuw toe en maak voor elke app een nieuwe toegangssleutel.

Instellingen > Algemeen > Over in het Phoenix-paneel toont welke editie actief is.

Om terug te gaan, verwijder je de integratie, de-installeer je Phoenix MCP Pro in de Marktplaats en installeer je Phoenix MCP. Herstart daarna Home Assistant, voeg de integratie toe en stel je accounts en sleutels opnieuw in.

## Versies

Pro verschijnt samen met Phoenix MCP en heeft hetzelfde versienummer.

## Documentatie en problemen

De Gids in het paneel beschrijft beide edities; secties die Pro nodig hebben, zijn gemarkeerd met PRO. Meld problemen met de eigen tools van Pro hier, en al het andere bij [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
