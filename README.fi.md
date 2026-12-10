# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | **Suomi**

Phoenix MCP Pro on [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) ilman Home Assistant -järjestelmän Markkinapaikan rajoituksia. Se on sama integraatio, joka on koottu samasta koodista, ja siinä ovat samat käyttöavaimet, käyttöoikeudet, suojakaiteet ja hyväksynnät.

## Mitä Pro lisää

- Muuta configuration.yaml-tiedostoa ja sen sisällyttämiä YAML-tiedostoja kokonaan tai avain kerrallaan, ja luo ja korvaa tekstitiedostoja mukautettuja kortteja, teemoja ja malleja varten. Jokaisen muutoksen voi palauttaa Muutokset-ikkunasta.
- Muuta ESPHome-laitetiedostoja Device Builderin kautta: muokkaa, luo, palauta, arkistoi ja nimeä niitä uudelleen, lisää komponentteja ja automaatioita ja tallenna arvoja ESPHomen secrets.yaml-tiedostoon. Salaisuuden arvon kirjoitat itse hyväksyessäsi, ei koskaan agentti.
- Muuta automaatioita, skriptejä ja tilanteita tiedostoissa, jotka configuration.yaml sisällyttää.
- Muuta kodin sijaintia, aikavyöhykettä, maata, valuuttaa, kieltä ja yksikköjärjestelmää. Jokainen muutos odottaa hyväksyntääsi.
- Lisää korjauksia Kuntotarkastukseen löydöksille, jotka vaativat YAML-muokkausta, kuten hyvin paljon tallentavan entiteetin jättäminen pois tallentimesta, luotettujen verkkojen poistaminen tai salasanan siirtäminen secrets.yaml-tiedostoon.
- Pidä Agent Chatin vastaus käynnissä, kun sen sivu on piilossa.
- Kerää virheenkorjauslokit kaikista integraatioista niille käyttöavaimille, joille annat luvan lukea niitä.

## Asennus

Pro korvaa Markkinapaikan painoksen; niitä ei voi asentaa rinnakkain. Markkinapaikka poistaa Phoenix MCP:n asennuksen vasta, kun olet poistanut sen integraation. Integraation poistaminen kumoaa käyttöavaimesi ja poistaa tekoälypalvelujen tilisi. Suojakaiteet, asetukset, lokit ja muutoshistoria säilyvät, ja Pro ottaa ne käyttöön.

1. Poista Phoenix MCP -integraatio kohdasta Asetukset > Laitteet ja palvelut.
2. Avaa Phoenix MCP Markkinapaikassa ja poista sen asennus.
3. Avaa Markkinapaikassa **Lisää linkistä**, kirjoita `https://github.com/leecaochang/Phoenix-MCP-Pro` kohtaan **GitHub-linkki** ja valitse **Lisää**. Jos Markkinapaikka kysyy tyyppiä, valitse **Integraatio**. Lisääminen vaatii GitHub-yhteyden, jota Home Assistant pyytää, kun valitset **Lisää**.
4. Asenna Phoenix MCP Pro ja käynnistä sitten Home Assistant uudelleen.
5. Lisää Phoenix MCP kohdassa Asetukset > Laitteet ja palvelut. Lisää sitten tekoälypalvelujen tilisi uudelleen ja luo uusi käyttöavain jokaiselle sovellukselle.

Phoenix-paneelin kohta Asetukset > Yleiset > Tietoja näyttää, mikä painos on käytössä.

Palataksesi takaisin poista integraatio, poista Phoenix MCP Pro -integraation asennus Markkinapaikassa ja asenna Phoenix MCP. Käynnistä sitten Home Assistant uudelleen, lisää integraatio ja määritä tilisi ja avaimesi uudelleen.

## Versiot

Pro julkaistaan yhdessä Phoenix MCP:n kanssa, ja sillä on sama versio.

## Dokumentaatio ja ongelmat

Paneelin opas kattaa molemmat painokset; Prota vaativat osiot on merkitty merkinnällä PRO. Ilmoita Pron omia työkaluja koskevista ongelmista täällä ja kaikesta muusta [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) -projektissa.
