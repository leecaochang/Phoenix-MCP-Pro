# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | **Italiano** | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro è [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) senza i limiti del Marketplace di Home Assistant. È la stessa integrazione, compilata dallo stesso codice, con le stesse chiavi di accesso, autorizzazioni, regole MESA e approvazioni. Pro aggiunge gli strumenti che il Marketplace non consente, come la modifica di YAML e file.

Ogni strumento Pro dipende da una propria capacità. È impostata su Nega finché non la cambi, tranne su una chiave la cui Persona la include, dove parte da Conferma.

## Cosa aggiunge Pro

- Modifica configuration.yaml e i file YAML che include, per intero o una chiave alla volta, e crea e sostituisci file di testo per schede personalizzate, temi e modelli. Ogni modifica può essere ripristinata da Modifiche.
- Modifica i file dei dispositivi ESPHome tramite il Device Builder: modificali, creali, ripristinali, archiviali e rinominali, aggiungi componenti e automazioni e salva valori nel secrets.yaml di ESPHome. Il valore di un segreto lo digiti tu quando approvi, mai l'agente.
- Modifica automazioni, script e scene nei file inclusi da configuration.yaml.
- Modifica la posizione della casa, il fuso orario, il paese, la valuta, la lingua e il sistema di unità. Ogni modifica attende la tua approvazione.
- Più riparazioni in Salute per i rilevamenti che richiedono una modifica YAML, come escludere dal registratore un'entità che scrive troppi dati, rimuovere le reti attendibili o spostare una password in secrets.yaml.
- Mantieni attiva una risposta di Agent Chat mentre la sua pagina è nascosta.
- Acquisisci i registri di debug di tutte le integrazioni, per le chiavi di accesso a cui permetti di leggerli.

## Installazione

Pro sostituisce l'edizione del Marketplace; le due non possono essere installate insieme. Le tue chiavi di accesso, impostazioni e cronologia restano, perché Home Assistant le memorizza separatamente dai file dell'integrazione.

1. Nel Marketplace, apri Phoenix MCP e disinstallalo. Non eliminare l'integrazione Phoenix MCP in Impostazioni > Dispositivi e servizi.
2. Nel Marketplace, apri **Aggiungi dal collegamento**, inserisci `https://github.com/leecaochang/Phoenix-MCP-Pro` come **Collegamento GitHub** e seleziona **Aggiungi**. Se il Marketplace chiede il tipo, scegli **Integrazione**. L'aggiunta richiede una connessione a GitHub, che Home Assistant ti chiede quando selezioni **Aggiungi**.
3. Installa Phoenix MCP Pro, poi riavvia Home Assistant.

Impostazioni > Generale > Informazioni nel pannello Phoenix mostra quale edizione è in esecuzione. Se installi Pro senza prima disinstallare Phoenix MCP, Pro segnala una riparazione in Home Assistant: il Marketplace elenca ancora l'edizione del Marketplace, quindi il suo prossimo aggiornamento sostituirebbe Pro.

Per tornare indietro, disinstalla Phoenix MCP Pro nel Marketplace e installa di nuovo Phoenix MCP. Le concessioni delle capacità di Pro vengono eliminate. Se torni a Pro, le chiavi ancora su una Persona che le include le riottengono su Conferma, e le altre ripartono da Nega.

## Versioni

Pro viene rilasciato insieme a Phoenix MCP e ha la stessa versione. Una correzione che serve solo a Pro aggiunge un quarto numero, come 2.4.0.1.

## Documentazione e problemi

La Guida nel pannello documenta entrambe le edizioni; le pagine e le sezioni che richiedono Pro sono contrassegnate con PRO. Segnala qui i problemi con gli strumenti propri di Pro, e tutto il resto in [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
