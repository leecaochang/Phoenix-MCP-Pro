# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | **Norsk Bokmål** | [Suomi](README.fi.md)

Phoenix MCP Pro er [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) uten begrensningene i Markedsplassen for Home Assistant. Det er den samme integrasjonen, bygget fra den samme koden, med de samme tilgangsnøklene, tillatelsene, MESA-reglene og godkjenningene. Pro legger til verktøyene Markedsplassen ikke tillater, som å redigere YAML og filer.

Hvert Pro-verktøy ligger bak sin egen kapabilitet. Den står på Nekt til du endrer den, unntatt på en nøkkel der personaen omfatter den, der starter den på Bekreft.

## Dette legger Pro til

- Endre configuration.yaml og YAML-filene den inkluderer, i sin helhet eller én nøkkel om gangen, og opprett og erstatt tekstfiler for egendefinerte kort, temaer og maler. Hver endring kan gjenopprettes fra Endringer.
- Endre ESPHome-enhetsfiler via Device Builder: rediger, opprett, gjenopprett og arkiver dem eller gi dem nytt navn, legg til komponenter og automasjoner, og lagre verdier i ESPHome sin secrets.yaml. Verdien til en hemmelighet skriver du selv når du godkjenner, aldri agenten.
- Endre automasjoner, skript og scener i filer som configuration.yaml inkluderer.
- Endre hjemmets plassering, tidssone, land, valuta, språk og enhetssystem. Hver endring venter på godkjenningen din.
- Flere reparasjoner i Helsesjekk for funn som krever en YAML-endring, som å utelate en entitet som registrerer svært mye fra recorderen, fjerne klarerte nettverk eller flytte et passord til secrets.yaml.
- La et svar i Agent Chat fortsette mens siden er skjult.
- Samle inn feilsøkingslogger fra alle integrasjoner, for tilgangsnøklene du lar lese dem.

## Installasjon

Pro erstatter utgaven fra Markedsplassen; de to kan ikke installeres side om side. Tilgangsnøklene, innstillingene og historikken din beholdes, fordi Home Assistant lagrer dem atskilt fra filene til integrasjonen.

1. Åpne Phoenix MCP i Markedsplassen og avinstaller det. Ikke slett integrasjonen Phoenix MCP under Innstillinger > Enheter og tjenester.
2. Åpne **Legg til fra lenke** i Markedsplassen, skriv inn `https://github.com/leecaochang/Phoenix-MCP-Pro` som **GitHub-lenke**, og velg **Legg til**. Hvis Markedsplassen spør om typen, velger du **Integrasjon**. Å legge til krever en GitHub-tilkobling, som Home Assistant ber om når du velger **Legg til**.
3. Installer Phoenix MCP Pro, og start deretter Home Assistant på nytt.

Innstillinger > Generelt > Om i Phoenix-panelet viser hvilken utgave som kjører. Hvis du installerer Pro uten å avinstallere Phoenix MCP først, oppretter Pro en reparasjon i Home Assistant: Markedsplassen viser fortsatt utgaven fra Markedsplassen, så den neste oppdateringen av den ville erstattet Pro.

For å gå tilbake avinstallerer du Phoenix MCP Pro i Markedsplassen og installerer Phoenix MCP igjen. Tildelinger av Pros kapabiliteter fjernes. Hvis du går tilbake til Pro, får nøkler som fortsatt bruker en persona som omfatter dem, dem tilbake på Bekreft, og resten starter på Nekt.

## Versjoner

Pro utgis sammen med Phoenix MCP og har samme versjon. En retting som bare Pro trenger, legger til et fjerde tall, for eksempel 2.4.0.1.

## Dokumentasjon og problemer

Veiledningen i panelet dokumenterer begge utgavene; sider og avsnitt som krever Pro, er merket PRO. Rapporter problemer med Pros egne verktøy her, og alt annet i [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
