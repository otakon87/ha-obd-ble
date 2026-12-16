# Twingo · Veepeak BLE e Vgate iCar Pro 2S

**Versione locale 0.3.1a7** — Il profilo Renault richiede sempre un'azione manuale a veicolo fermo. Nessuna modifica al firmware ESPHome. Non è stato eseguito alcun test fisico con il Vgate.

## Configurazione e sostituzione

1. Aggiornare i file seguendo la [guida di installazione](TWINGO_TEST.md). Per una Twingo già configurata con la Veepeak non occorre ricreare la voce. Le vecchie configurazioni usano Auto.
2. Quando è disponibile il nuovo adattatore, lasciare che Home Assistant riceva l'annuncio BLE. Un nome possibile è **IOS-Vlink**. In **Impostazioni → Dispositivi e servizi → OBD BLE Vehicle Monitor**, aprire il menu della voce **Twingo → Riconfigura**. Se appare anche un nuovo dispositivo scoperto, usare comunque la voce Twingo originale.
3. Scegliere l'indirizzo BLE del dispositivo giusto oppure digitarlo. Controllare l'indirizzo anche se il nome coincide. La schermata mostra anche dispositivi estranei. Un nome o un UUID pubblicizzato fornisce un indizio. La verifica richiede la connessione. Non scegliere il BMS. Evitare collegamenti simultanei da telefono.
4. Scegliere **Auto (GATT)** oppure vincolare il modello a **Veepeak BLE** o **Vgate iCar Pro 2S**. Salvare. Il cambio ricarica la voce e azzera la diagnostica in memoria. Prima di procedere salvare il rapporto precedente. Gli identificativi delle entità conservano la chiave iniziale per mantenere la continuità dello storico, anche se contengono il vecchio indirizzo. La tensione dell'adattatore riparte da sconosciuta.
5. Con JK regolare, slot libero, quadro acceso, auto ferma in P e freno di stazionamento inserito, eseguire **una volta** la prova **Solo adattatore BLE ed ELM327**. Lasciare disattivate prova estesa e riconnessione. Verificare che siano presenti il servizio atteso e un'identificazione ELM o STN. Attendere la disconnessione, verificare lo slot sul proxy e osservare il JK per almeno due minuti prima di una prova veicolo. Per tornare alla Veepeak ripetere la riconfigurazione con il suo indirizzo.
6. In caso di difficoltà, non avviare un ciclo di tentativi. Se si desidera ripristinare il codice precedente, prima riconfigurare la Veepeak sulla voce originale. Le versioni anteriori alla 0.3.1a4 usano il MAC attivo come identificativo delle entità. In alternativa ripristinare il backup anteriore alla sostituzione.

Esempio per **Strumenti per sviluppatori → Azioni**. Compilare i campi con la voce Twingo e il sensore JK effettivi. La conferma è valida soltanto a quadro acceso e nelle condizioni sopra indicate.

```yaml
action: obd_ble.twingo_test
data:
  config_entry_id: ID_DELLA_VOCE_TWINGO
  bms_sensor: sensor.sensore_numerico_jk
  stationary: true
  probe: adapter
  extended: false
  reconnect: false
```

Questa modalità usa solo `ATI` e, dopo il riconoscimento, `ATRV`. Se la tensione non è disponibile il rapporto può avere `voltage: null`. Nessun reset ELM, cambio di protocollo o richiesta OBD in questa modalità. La connessione BLE può influire sul consumo del dispositivo, quindi non impiegarla per verificare lo standby.

## Identificazione BLE

| Famiglia | Servizio | Notifica | Scrittura | Evidenza |
|---|---|---|---|---|
| Veepeak OBDCheck BLE | FFF0 | FFF1 | FFF2 | Osservata sulla Twingo con la 0.3.1a1, ATI ELM327 v2.2. |
| Vgate iCar Pro 2S | 18F0 | 2AF0 | 2AF1 | Segnalata su altri dispositivi, simulata localmente. Da verificare sull'esemplare in arrivo. |

Per Veepeak sono ammesse anche direzioni invertite se coerenti con le proprietà. Per il 2S si richiede la coppia documentata e si preferisce la scrittura con risposta quando disponibile. Le notifiche e la scrittura devono appartenere allo stesso servizio. La modalità Auto riconosce una sola configurazione valida per volta. La scelta manuale restringe le possibilità, senza saltare i controlli. Nessun tentativo su un servizio seriale arbitrario. La compatibilità GATT non identifica in modo univoco il produttore.

**Fonti Vgate** — [Segnalazione di prova diretta del 2S in Home Assistant](https://github.com/dala318/obd2_ble/issues/23) e [tabella BLE del progetto ESP32-S3-Touch-OBD2](https://github.com/Gnzlt/ESP32-S3-Touch-OBD2/blob/5496bea7337f73a3d9cad6525b446fa84f1dda00/main/ble/obd_link.c). Consultati nomi e identificativi tecnici. I riferimenti a varianti iCar Pro precedenti o a 18F1/18F2 non bastano per riconoscere il 2S. Nessun sorgente esterno importato.

## Protezione del proxy e riconnessione

- Un blocco condiviso serializza le prove Twingo. Si usa il dispositivo associato alla voce. Nessuna scansione dedicata, connessione all'avvio o al ritorno di un annuncio, polling in background, comando di risveglio o mantenimento in vita.
- Il sensore JK deve essere numerico, recente e non ripristinato. La verifica avviene prima del collegamento, prima di ogni scrittura BLE e ogni secondo durante le attese. Con un campione più vecchio di 20 s la prova viene rifiutata o interrotta. Verificare la cadenza normale per un minuto prima di partire.
- Si consulta la disponibilità riportata da HA per l'ultima sorgente connettibile. `busy` blocca la prova. A quadro spento, durante la prova di ricarica si richiede `free` sia prima della prova sia immediatamente prima del collegamento. A quadro acceso con `unknown` verificare lo slot manualmente, è consentito soltanto il tentativo iniziale finché il dato resta sconosciuto. La sorgente scelta da HA può cambiare. Il controllo non riserva lo slot e non esclude un'interruzione breve del JK.
- Una connessione di norma. Se esplicitamente autorizzato mediante `reconnect`, è possibile un solo secondo tentativo per un errore BLE o di sistema durante la preparazione GATT. Richiede disconnessione confermata, 3 secondi di attesa, almeno un nuovo invio del JK dall'inizio della prova, JK ancora regolare, slot segnalato libero e nuova risoluzione del dispositivo. Nessuna ripetizione dopo timeout, incompatibilità GATT, comandi ELM già inviati o silenzio delle centraline.
- Scadenze massime di 12 s per connessione, 40 s complessivi e 4 s per la chiusura finale. Il limite di ciascun comando include scrittura e risposta. I tentativi manuali dopo insuccessi consecutivi richiedono attese di 120, 240, 480, poi 960 s al massimo. Una prova riuscita senza silenzi riporta la pausa a 120 s. Il contatore è condiviso in memoria, non avvia da solo una connessione e si azzera al riavvio di Core.

## Come leggere la diagnostica

| Campo | Significato |
|---|---|
| `adapter` | Selezione, tentativi, servizio e caratteristiche GATT, scrittura con o senza risposta, identificazione ATI, tensione, stato slot iniziale e pausa. `slot_busy` o `unavailable` possono precedere qualsiasi collegamento. |
| `adapter.error` | `model_mismatch` indica modello forzato incompatibile. `unsupported_service` indica servizio sconosciuto. `invalid_characteristics` indica coppia o proprietà inattese. `ambiguous_layout` indica più corrispondenze. In questi casi non partono comandi. |
| `vehicle` | Nella risposta dell'azione riepiloga il tentativo corrente. Nella diagnostica scaricata conserva l'ultima prova arrivata alla fase OBD con richieste, letture e confronti. Verificare l'ora. Una prova del solo adattatore non la sovrascrive. |
| `last_test` | Ultima azione completata con relativo registro filtrato. La prova del solo adattatore sostituisce questo registro. Archiviare localmente ogni risposta che si vuole conservare. |
| `disconnect` | `ok` indica chiusura software. Con `unconfirmed`, errori JK o anomalie dell'auto, fermarsi e verificare lo slot e il recupero del JK. |

## Standby e risveglio ancora da validare

La descrizione di ciascun modello prevede capacità distinte per standby e risveglio. Sul Vgate sono entrambe `unverified`. La diagnostica legge solo l'età dell'ultimo annuncio connettibile già in cache, se disponibile. Lo stato energetico rimane `unknown` e i comandi di risveglio sono disabilitati. Assenza di annunci, assenza di risposta CAN e riduzione della corrente assorbita sono fenomeni diversi.

Per la futura verifica fisica annotare l'ora di spegnimento, l'andamento degli annunci e la continuità del JK senza effettuare interrogazioni. Al successivo utilizzo normale annotare il primo annuncio e provare una singola connessione con quadro acceso. Una misura indipendente della corrente assorbita è necessaria per concludere che il consumo sia realmente diminuito. Non estrapolare tempi o soglie dal Bluetooth 5.2 o da un'altra vettura.

## Struttura del codice

- `elm/adapters.py` descrive i modelli, gli indizi pubblicitari e le coppie GATT consentite.
- `elm/transport.py` gestisce collegamento, frammenti, notifiche, riconnessione controllata e chiusura.
- `elm/elm327.py` e `elm/obd.py` gestiscono i comandi e le risposte ELM, l'indirizzamento e ISO-TP.
- `vehicles/renault_twingo.py` mantiene gli stessi parametri e le stesse formule della 0.3.1a3. `vehicles/twingo_sweep.py` orchestra i piani limitati di lettura.
- `config_flow.py`, `twingo.py`, `diagnostics.py` e le piattaforme HA gestiscono configurazione, azione, controllo JK, diagnostica ed entità.
