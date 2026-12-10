# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | **Norsk Bokmål** | [Suomi](README.fi.md)

Phoenix MCP Pro er [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) uten begrensningene i Markedsplassen for Home Assistant. Det er den samme integrasjonen, bygget fra den samme koden, med de samme tilgangsnøklene, tillatelsene, rekkverkene og godkjenningene.

## Dette legger Pro til

- Endre configuration.yaml og YAML-filene den inkluderer, i sin helhet eller én nøkkel om gangen, og opprett og erstatt tekstfiler for egendefinerte kort, temaer og maler. Hver endring kan gjenopprettes fra Endringer.
- Endre ESPHome-enhetsfiler via Device Builder: rediger, opprett, gjenopprett og arkiver dem eller gi dem nytt navn, legg til komponenter og automasjoner, og lagre verdier i ESPHome sin secrets.yaml. Verdien til en hemmelighet skriver du selv når du godkjenner, aldri agenten.
- Endre automasjoner, skript og scener i filer som configuration.yaml inkluderer.
- Endre hjemmets plassering, tidssone, land, valuta, språk og enhetssystem. Hver endring venter på godkjenningen din.
- Flere reparasjoner i Helsesjekk for funn som krever en YAML-endring, som å utelate en entitet som registrerer svært mye fra recorderen, fjerne klarerte nettverk eller flytte et passord til secrets.yaml.
- La et svar i Agent Chat fortsette mens siden er skjult.
- Samle inn feilsøkingslogger fra alle integrasjoner, for tilgangsnøklene du lar lese dem.

## Installasjon

Pro erstatter utgaven fra Markedsplassen; de to kan ikke installeres side om side. Markedsplassen avinstallerer Phoenix MCP først når du har slettet integrasjonen. Når du sletter integrasjonen, trekkes tilgangsnøklene tilbake, og kontoene hos AI-leverandører fjernes. Rekkverk, innstillinger, logger og endringshistorikk beholdes, og Pro overtar dem.

1. Slett integrasjonen Phoenix MCP under Innstillinger > Enheter og tjenester.
2. Åpne Phoenix MCP i Markedsplassen og avinstaller det.
3. Åpne **Legg til fra lenke** i Markedsplassen, skriv inn `https://github.com/leecaochang/Phoenix-MCP-Pro` som **GitHub-lenke**, og velg **Legg til**. Hvis Markedsplassen spør om typen, velger du **Integrasjon**. Å legge til krever en GitHub-tilkobling, som Home Assistant ber om når du velger **Legg til**.
4. Installer Phoenix MCP Pro, og start deretter Home Assistant på nytt.
5. Legg til Phoenix MCP under Innstillinger > Enheter og tjenester. Legg deretter til kontoene hos AI-leverandører igjen, og opprett en ny tilgangsnøkkel for hver app.

Innstillinger > Generelt > Om i Phoenix-panelet viser hvilken utgave som kjører.

For å gå tilbake sletter du integrasjonen, avinstallerer Phoenix MCP Pro i Markedsplassen og installerer Phoenix MCP. Start deretter Home Assistant på nytt, legg til integrasjonen, og sett opp kontoene og nøklene igjen.

## Versjoner

Pro utgis sammen med Phoenix MCP og har samme versjon.

## Dokumentasjon og problemer

Veiledningen i panelet dokumenterer begge utgavene; avsnitt som krever Pro, er merket PRO. Rapporter problemer med Pros egne verktøy her, og alt annet i [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
