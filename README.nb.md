# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | **Norsk Bokmål** | [Suomi](README.fi.md)

Phoenix MCP Pro er [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) uten begrensningene i Marketplace for Home Assistant. Det er den samme integrasjonen, bygget fra den samme koden, med de samme tilgangsnøklene, tillatelsene, rekkverkene og godkjenningene.

## Dette legger Pro til

- Endre configuration.yaml og YAML-filene den inkluderer, i sin helhet eller én nøkkel om gangen, og opprett og erstatt tekstfiler for egendefinerte kort, temaer og maler. De fleste endringer kan gjenopprettes fra Endringer.
- Endre ESPHome-enhetsfiler via Device Builder: rediger, opprett, gjenopprett og arkiver dem eller gi dem nytt navn, legg til komponenter og automasjoner, og lagre verdier i ESPHome sin secrets.yaml. Verdien til en hemmelighet skriver du selv når du godkjenner, aldri agenten.
- Endre automasjoner, skript og scener i filer som configuration.yaml inkluderer.
- Endre hjemmets plassering, tidssone, land, valuta, språk og måleenheter. Hver endring venter på godkjenningen din.
- Flere reparasjoner i Helsesjekk for funn som krever en YAML-endring, som å utelate en entitet som registrerer svært mye fra recorderen, fjerne klarerte nettverk eller flytte et passord til secrets.yaml.
- Installer en integrasjon på nytt fra Marketplace i den installerte versjonen, for å reparere manglende eller skadede filer. Hver slik installasjon venter på godkjenningen din.
- La et svar i Agent Chat fortsette mens siden er skjult.
- Samle inn feilsøkingslogger fra alle integrasjoner, for tilgangsnøklene du lar lese dem.

## Installasjon

Pro erstatter Marketplace-utgaven; de to kan ikke installeres side om side. Marketplace avinstallerer Phoenix MCP først når du har slettet integrasjonen. Slettingen fjerner vanligvis tilgangsnøklene, AI-leverandørkontoene og mange innstillinger. Trinn 1 beholder dem i et døgn, og Pro overtar dem.

Hvis du ikke har installert Marketplace-utgaven, går du rett til trinn 4.

1. Åpne Innstillinger > Sikkerhet i Phoenix-panelet, velg **Behold innstillinger**, og skriv `KEEP` for å bekrefte.
2. Slett integrasjonen Phoenix MCP under Innstillinger > Enheter og tjenester. Hvis Home Assistant spør om det også skal avinstalleres, velger du **Avinstaller** og hopper over trinn 3.
3. Åpne Phoenix MCP i Marketplace og avinstaller det.
4. Åpne **Legg til fra lenke** i Marketplace, skriv inn `https://github.com/leecaochang/Phoenix-MCP-Pro` som **GitHub-lenke**, og velg **Legg til**.
5. Installer Phoenix MCP Pro, og start deretter Home Assistant på nytt.
6. Legg til Phoenix MCP under Innstillinger > Enheter og tjenester.

Innstillinger > Generelt > Om i Phoenix-panelet viser hvilken utgave som kjører.

For å gå tilbake velger du **Behold innstillinger** igjen og sletter integrasjonen. Avinstaller Phoenix MCP Pro i Marketplace, og installer Phoenix MCP. Start deretter Home Assistant på nytt, og legg til integrasjonen.

## Versjoner

Pro utgis sammen med Phoenix MCP og har samme versjon. En retting som bare Pro trenger, legger til et fjerde tall, for eksempel 3.0.0.1.

## Dokumentasjon og problemer

Veiledningen i panelet dokumenterer begge utgavene; avsnitt som krever Pro, er merket PRO. Rapporter problemer med Pros egne verktøy her, og alt annet i [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
