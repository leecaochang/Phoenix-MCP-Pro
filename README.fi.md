# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | **Suomi**

Phoenix MCP Pro on [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) ilman Home Assistant -järjestelmän Markkinapaikan rajoituksia. Se on sama integraatio, joka on koottu samasta koodista, ja siinä ovat samat käyttöavaimet, käyttöoikeudet, MESA-säännöt ja hyväksynnät. Pro lisää työkalut, joita Markkinapaikka ei salli, kuten YAML:n ja tiedostojen muokkaamisen.

Jokainen Pro-työkalu on oman ominaisuutensa takana. Ominaisuus on Kiellä-tilassa, kunnes muutat sen, paitsi avaimella, jonka persona sisältää sen: siinä se alkaa Vahvista-tilasta.

## Mitä Pro lisää

- Muuta configuration.yaml-tiedostoa ja sen sisällyttämiä YAML-tiedostoja kokonaan tai avain kerrallaan, ja luo ja korvaa tekstitiedostoja mukautettuja kortteja, teemoja ja malleja varten. Jokaisen muutoksen voi palauttaa Muutokset-ikkunasta.
- Muuta ESPHome-laitetiedostoja Device Builderin kautta: muokkaa, luo, palauta, arkistoi ja nimeä niitä uudelleen, lisää komponentteja ja automaatioita ja tallenna arvoja ESPHomen secrets.yaml-tiedostoon. Salaisuuden arvon kirjoitat itse hyväksyessäsi, ei koskaan agentti.
- Muuta automaatioita, skriptejä ja tilanteita tiedostoissa, jotka configuration.yaml sisällyttää.
- Muuta kodin sijaintia, aikavyöhykettä, maata, valuuttaa, kieltä ja yksikköjärjestelmää. Jokainen muutos odottaa hyväksyntääsi.
- Lisää korjauksia Kuntotarkastukseen löydöksille, jotka vaativat YAML-muokkausta, kuten hyvin paljon tallentavan entiteetin jättäminen pois tallentimesta, luotettujen verkkojen poistaminen tai salasanan siirtäminen secrets.yaml-tiedostoon.
- Pidä Agent Chatin vastaus käynnissä, kun sen sivu on piilossa.
- Kerää virheenkorjauslokit kaikista integraatioista niille käyttöavaimille, joille annat luvan lukea niitä.

## Asennus

Pro korvaa Markkinapaikan painoksen; niitä ei voi asentaa rinnakkain. Käyttöavaimesi, asetuksesi ja historiasi säilyvät, koska Home Assistant tallentaa ne erillään integraation tiedostoista.

1. Avaa Phoenix MCP Markkinapaikassa ja poista sen asennus. Älä poista Phoenix MCP -integraatiota kohdasta Asetukset > Laitteet ja palvelut.
2. Avaa Markkinapaikassa **Lisää linkistä**, kirjoita `https://github.com/leecaochang/Phoenix-MCP-Pro` kohtaan **GitHub-linkki** ja valitse **Lisää**. Jos Markkinapaikka kysyy tyyppiä, valitse **Integraatio**. Lisääminen vaatii GitHub-yhteyden, jota Home Assistant pyytää, kun valitset **Lisää**.
3. Asenna Phoenix MCP Pro ja käynnistä sitten Home Assistant uudelleen.

Phoenix-paneelin kohta Asetukset > Yleiset > Tietoja näyttää, mikä painos on käytössä. Jos asennat Pron poistamatta ensin Phoenix MCP:n asennusta, Pro luo korjauksen Home Assistant -järjestelmään: Markkinapaikka listaa yhä Markkinapaikan painoksen, joten sen seuraava päivitys korvaisi Pron.

Palataksesi takaisin poista Phoenix MCP Pro -integraation asennus Markkinapaikassa ja asenna Phoenix MCP uudelleen. Pron ominaisuuksien myönnöt poistetaan. Jos palaat Prohon, avaimet, jotka käyttävät yhä ne sisältävää personaa, saavat ne takaisin Vahvista-tilassa, ja muut ovat Kiellä-tilassa.

## Versiot

Pro julkaistaan yhdessä Phoenix MCP:n kanssa, ja sillä on sama versio. Korjaus, jota vain Pro tarvitsee, lisää neljännen numeron, esimerkiksi 2.4.0.1.

## Dokumentaatio ja ongelmat

Paneelin opas kattaa molemmat painokset; Prota vaativat sivut ja osiot on merkitty merkinnällä PRO. Ilmoita Pron omia työkaluja koskevista ongelmista täällä ja kaikesta muusta [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues) -projektissa.
