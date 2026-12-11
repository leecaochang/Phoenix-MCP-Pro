# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | **Italiano** | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro è [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) senza le restrizioni del Marketplace di Home Assistant. È la stessa integrazione, compilata dallo stesso codice, con le stesse chiavi di accesso, autorizzazioni, guardrail e approvazioni.

## Cosa aggiunge Pro

- Modifica configuration.yaml e i file YAML che include, per intero o una chiave alla volta, e crea e sostituisci file di testo per schede personalizzate, temi e modelli. La maggior parte delle modifiche può essere ripristinata da Modifiche.
- Modifica i file dei dispositivi ESPHome tramite il Device Builder: modificali, creali, ripristinali, archiviali e rinominali, aggiungi componenti e automazioni e salva valori nel secrets.yaml di ESPHome. Il valore di un segreto lo digiti tu quando approvi, mai l'agente.
- Modifica automazioni, script e scene nei file inclusi da configuration.yaml.
- Modifica la posizione della casa, il fuso orario, il paese, la valuta, la lingua e il sistema di unità. Ogni modifica attende la tua approvazione.
- Più riparazioni in Salute per i rilevamenti che richiedono una modifica YAML, come escludere dal registratore un'entità che scrive troppi dati, rimuovere le reti attendibili o spostare una password in secrets.yaml.
- Reinstalla un'integrazione dal Marketplace nella versione installata, per riparare file mancanti o danneggiati. Ogni reinstallazione attende la tua approvazione.
- Mantieni attiva una risposta di Agent Chat mentre la sua pagina è nascosta.
- Acquisisci i registri di debug di tutte le integrazioni, per le chiavi di accesso a cui permetti di leggerli.

## Installazione

Pro sostituisce l'edizione del Marketplace; le due non possono essere installate insieme. Il Marketplace disinstalla Phoenix MCP solo dopo che hai eliminato la sua integrazione. L'eliminazione dell'integrazione revoca le tue chiavi di accesso e rimuove i tuoi account dei provider di IA. Cancella anche le impostazioni del controllo di salute, dell'agente vocale, di Assist, delle attività di IA e del provider di decisioni. I guardrail, le altre impostazioni, i registri e la cronologia delle modifiche restano, e Pro li riprende.

Se non hai installato l'edizione del Marketplace, vai direttamente al passaggio 3.

1. In Impostazioni > Dispositivi e servizi, elimina l'integrazione Phoenix MCP.
2. Nel Marketplace, apri Phoenix MCP e disinstallalo.
3. Nel Marketplace, apri **Aggiungi dal collegamento**, inserisci `https://github.com/leecaochang/Phoenix-MCP-Pro` come **Collegamento GitHub** e seleziona **Aggiungi**.
4. Installa Phoenix MCP Pro, poi riavvia Home Assistant.
5. In Impostazioni > Dispositivi e servizi, aggiungi Phoenix MCP. Poi aggiungi di nuovo i tuoi account dei provider di IA e crea una nuova chiave di accesso per ogni app.

Impostazioni > Generale > Informazioni nel pannello Phoenix mostra quale edizione è in esecuzione.

Per tornare indietro, elimina l'integrazione, disinstalla Phoenix MCP Pro nel Marketplace e installa Phoenix MCP. Poi riavvia Home Assistant, aggiungi l'integrazione e configura di nuovo account e chiavi.

## Versioni

Pro viene rilasciato insieme a Phoenix MCP e ha la stessa versione. Una correzione che serve solo a Pro aggiunge un quarto numero, come 3.0.0.1.

## Documentazione e problemi

La Guida nel pannello documenta entrambe le edizioni; le sezioni che richiedono Pro sono contrassegnate con PRO. Segnala qui i problemi con gli strumenti propri di Pro, e tutto il resto in [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
