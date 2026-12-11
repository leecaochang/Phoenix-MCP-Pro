# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | **Dansk** | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro er [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) uden begrænsningerne i Marketplace for Home Assistant. Det er den samme integration, bygget fra den samme kode, med de samme adgangsnøgler, tilladelser, rækværker og godkendelser.

## Det tilføjer Pro

- Ændr configuration.yaml og de YAML-filer, den inkluderer, samlet eller én nøgle ad gangen, og opret og erstat tekstfiler til brugerdefinerede kort, temaer og skabeloner. De fleste ændringer kan gendannes fra Ændringer.
- Ændr ESPHome-enhedsfiler via Device Builder: redigér, opret, gendan, arkivér og omdøb dem, tilføj komponenter og automatiseringer, og gem værdier i ESPHomes secrets.yaml. Værdien af en hemmelighed skriver du selv, når du godkender, aldrig agenten.
- Ændr automatiseringer, scripts og scener i filer, som configuration.yaml inkluderer.
- Ændr hjemmets placering, tidszone, land, valuta, sprog og måleenheder. Hver ændring venter på din godkendelse.
- Flere reparationer i Sundhedstjek for fund, der kræver en YAML-redigering, som at udelukke en entitet, der registrerer meget, fra recorderen, fjerne betroede netværk eller flytte en adgangskode til secrets.yaml.
- Geninstallér en integration fra Marketplace i den installerede version for at reparere manglende eller beskadigede filer. Hver geninstallation venter på din godkendelse.
- Lad et svar i Agent Chat fortsætte, mens siden er skjult.
- Indsaml fejlfindingslogge fra alle integrationer for de adgangsnøgler, du lader læse dem.

## Installation

Pro erstatter Marketplace-udgaven; de to kan ikke installeres side om side. Marketplace afinstallerer først Phoenix MCP, når du har slettet dens integration. Når du sletter integrationen, tilbagekaldes dine adgangsnøgler, og dine AI-udbyderkonti fjernes. Det rydder også indstillingerne for Sundhedstjek, Stemmeagent, Assist, AI-opgaver og beslutningsudbyderen. Rækværker, andre indstillinger, logge og ændringshistorik bevares, og Pro overtager dem.

Hvis du ikke har installeret Marketplace-udgaven, så gå direkte til trin 3.

1. Slet integrationen Phoenix MCP under Indstillinger > Enheder & tjenester.
2. Åbn Phoenix MCP i Marketplace, og afinstallér det.
3. Åbn **Tilføj fra link** i Marketplace, indtast `https://github.com/leecaochang/Phoenix-MCP-Pro` som **GitHub-link**, og vælg **Tilføj**.
4. Installér Phoenix MCP Pro, og genstart derefter Home Assistant.
5. Tilføj Phoenix MCP under Indstillinger > Enheder & tjenester. Tilføj derefter dine AI-udbyderkonti igen, og opret en ny adgangsnøgle til hver app.

Indstillinger > Generelt > Om i Phoenix-panelet viser, hvilken udgave der kører.

For at skifte tilbage skal du slette integrationen, afinstallere Phoenix MCP Pro i Marketplace og installere Phoenix MCP. Genstart derefter Home Assistant, tilføj integrationen, og konfigurér dine konti og nøgler igen.

## Versioner

Pro udgives sammen med Phoenix MCP og har samme version. En rettelse, som kun Pro har brug for, tilføjer et fjerde tal, for eksempel 3.0.0.1.

## Dokumentation og problemer

Guiden i panelet dokumenterer begge udgaver; afsnit, der kræver Pro, er mærket PRO. Rapportér problemer med Pros egne værktøjer her og alt andet i [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
