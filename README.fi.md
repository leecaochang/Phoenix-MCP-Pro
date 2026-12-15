# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | **Suomi**

Phoenix MCP Pro on [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) ilman rajoituksia, jotka Home Assistant -järjestelmän Marketplace asettaa. Se on sama integraatio, joka on koottu samasta koodista, ja siinä ovat samat käyttöavaimet, käyttöoikeudet, suojakaiteet ja hyväksynnät.

## Mitä Pro lisää

- Muuta configuration.yaml-tiedostoa ja sen sisällyttämiä YAML-tiedostoja kokonaan tai avain kerrallaan, ja luo ja korvaa tekstitiedostoja mukautettuja kortteja, teemoja ja malleja varten. Useimmat muutokset voi palauttaa Muutokset-näkymästä.
- Muuta ESPHome-laitetiedostoja Device Builderin kautta: muokkaa, luo, palauta, arkistoi ja nimeä niitä uudelleen, lisää komponentteja ja automaatioita ja tallenna arvoja ESPHomen secrets.yaml-tiedostoon. Salaisuuden arvon kirjoitat itse hyväksyessäsi, ei koskaan agentti.
- Muuta automaatioita, skriptejä ja tilanteita tiedostoissa, jotka configuration.yaml sisällyttää.
- Muuta kodin sijaintia, aikavyöhykettä, maata, valuuttaa, kieltä ja yksikköjärjestelmää. Jokainen muutos odottaa hyväksyntääsi.
- Lisää ratkaisuja Kuntotarkastukseen havainnoille, jotka vaativat YAML-muokkausta, kuten hyvin paljon tallentavan entiteetin jättäminen pois tallentimesta, luotettujen verkkojen poistaminen tai salasanan siirtäminen secrets.yaml-tiedostoon.
- Asenna integraatio uudelleen Marketplacesta asennettuna olevassa versiossaan puuttuvien tai vioittuneiden tiedostojen korjaamiseksi. Jokainen uudelleenasennus odottaa hyväksyntääsi.
- Pidä Agent Chatin vastaus käynnissä, kun sen sivu on piilossa.
- Tallenna vianmäärityslokit kaikista integraatioista niille käyttöavaimille, joille annat luvan lukea niitä.

## Asennus

Pro korvaa Marketplace-painoksen; niitä ei voi asentaa rinnakkain. Marketplace poistaa Phoenix MCP:n asennuksen vasta, kun olet poistanut sen integraation. Poistaminen hävittää yleensä käyttöavaimesi, tekoälypalveluntarjoajien tilit ja monia asetuksia. Vaihe 1 säilyttää ne vuorokauden, ja Pro ottaa ne käyttöön.

Jos et ole asentanut Marketplace-painosta, siirry suoraan vaiheeseen 4.

1. Avaa Phoenix-paneelissa Asetukset > Turvallisuus, valitse **Säilytä asetukset** ja vahvista kirjoittamalla `KEEP`.
2. Poista Phoenix MCP -integraatio kohdasta Asetukset > Laitteet & palvelut. Jos Home Assistant kysyy, poistetaanko myös sen asennus, valitse **Poista** ja ohita vaihe 3.
3. Avaa Phoenix MCP Marketplacessa ja poista sen asennus.
4. Avaa Marketplacessa **Lisää linkistä**, kirjoita `https://github.com/leecaochang/Phoenix-MCP-Pro` kohtaan **GitHub-linkki** ja valitse **Lisää**.
5. Asenna Phoenix MCP Pro ja käynnistä sitten Home Assistant uudelleen.
6. Lisää Phoenix MCP kohdassa Asetukset > Laitteet & palvelut.

Phoenix-paneelin kohta Asetukset > Yleiset > Tietoja näyttää, mikä painos on käytössä.

Palataksesi takaisin valitse jälleen **Säilytä asetukset** ja poista integraatio. Poista Phoenix MCP Pro -integraation asennus Marketplacessa ja asenna Phoenix MCP. Käynnistä sitten Home Assistant uudelleen ja lisää integraatio.

## Versiot

Pro julkaistaan yhdessä Phoenix MCP:n kanssa, ja sillä on sama versio. Vain Pron tarvitsema korjaus lisää neljännen numeron, kuten 3.0.0.1.

## Dokumentaatio ja ongelmat

Paneelin opas kattaa molemmat painokset; Prota vaativat osiot on merkitty merkinnällä PRO. Ilmoita Pron omia työkaluja koskevista ongelmista täällä ja kaikesta muusta [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) -projektissa.
