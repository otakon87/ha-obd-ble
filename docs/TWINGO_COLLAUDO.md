# Collaudo Vgate iCar Pro 2S e Veepeak · Twingo Electric 22 kWh

Versione locale 1.0.1. Selezionare la modalità manuale per il laboratorio. La 0.3.1a8 ha permesso letture fisiche con la Vgate. Restano da verificare riposo e risveglio. Le simulazioni verificano il software. **L'idoneità a lasciare la chiavetta collegata resta indeterminata.** L'installazione da sola non avvia il monitoraggio né una connessione.

## Preparazione e prima prova

1. Conservare il rapporto della Veepeak e il backup della cartella precedente fuori da `custom_components`. Dal pacchetto estratto copiare solo `custom_components/obd_ble` nel percorso omonimo di Home Assistant, sostituendo la cartella precedente. Riavviare Core. Non modificare ESPHome, i limiti di connessione o la scansione passiva. Per tornare alla versione precedente arrestare l'osservazione, esportare, ripristinare la cartella e riavviare Core.
2. Chiudere le altre app OBD. Verificare che il JK BMS aggiorni regolarmente un sensore numerico da almeno un minuto. Controllare lo slot libero e l'annuncio BLE. Il Vgate può chiamarsi `IOS-Vlink`. Verificare l'indirizzo prima di selezionarlo. Un nome o un UUID non bastano a identificarlo.
3. Nella voce esistente **OBD BLE Vehicle Monitor → Twingo → Riconfigura**, scegliere l'indirizzo e il modello Vgate oppure Auto. Non aggiungere una seconda auto. Auto sceglie la disposizione GATT per l'indirizzo configurato. La sostituzione è bloccata durante una fase. Vedere [gestione adattatori](TWINGO_ADATTATORI.md).
4. **Solo con autorizzazione esplicita per la sessione**, nelle Azioni di Home Assistant selezionare `obd_ble.twingo_test`. Selezionare la Twingo e il sensore JK. Iniziare con `probe: adapter`, prova estesa e riconnessione disattivate. Solo ATI e ATRV. Controllare identificazione ELM/STN e GATT del Vgate (18F0, notifiche 2AF0, scrittura 2AF1) o della Veepeak (FFF0, FFF1/FFF2). Il Vgate provato ha esposto 18F0 con notifiche 2AF0 e scrittura 2AF1. Si esportano i soli identificatori riconosciuti e le proprietà pertinenti. `auth_indication` segnala un possibile problema di autenticazione. Nessun pairing automatico richiesto dal componente. Un collegamento riuscito non esclude un'associazione preesistente.
5. Richiedere `disconnect: ok`, controllare lo slot e attendere almeno due minuti. Esportare e verificare `sessions[-1].post`. In caso di JK irregolare, stato incompleto, slot non libero, errori o anomalie dell'auto fermarsi. Non ripetere tentativi a ciclo. La verifica riguarda la sorgente riportata da HA. Il percorso GATT effettivo può essere diverso.
6. Sempre con autorizzazione e condizioni valide, procedere per passi separati con `quick29` per EVC e LBC e `cells29` per celle e sonde. Confrontare quadro, SOC, autonomia, temperature ed eventuale chilometraggio realmente disponibile. Ripetere il punto 5 dopo ogni prova. La [guida alle letture](TWINGO_TEST.md) descrive i piani e i campi non ancora convalidati.

## Avviare il registro passivo

In **Strumenti per sviluppatori → Azioni** scegliere `obd_ble.twingo_lab` e richiedere la risposta. Il servizio amministrativo restituisce i risultati localmente. Gli identificativi negli esempi sono segnaposto. Lasciare assenti i sensori non disponibili.

```yaml
action: obd_ble.twingo_lab
data:
  config_entry_id: ID_VOCE_TWINGO
  operation: start
  phase: passive
  confirmed: true
  bms_sensor: sensor.esempio_runtime_jk
  proxy: jk-bms
  cover: cover.esempio_saracinesca
  soc: sensor.esempio_soc_renault
```

Usare `confirmed` solo dopo aver verificato le condizioni e il riferimento con la persona che ha spento l'auto. Se è indicata la saracinesca si usa il suo `last_changed` in stato chiuso. Confermare che corrisponda davvero allo spegnimento, specialmente dopo riavvii o passaggi da indisponibile. Se non corrisponde, omettere `cover` e avviare esattamente all'evento confermato. Nessuna apertura o chiusura viene comandata. Il tempo è registrato in UTC.

La raccolta termina a 24 ore oppure con `operation: stop`. L'avvio entro 15 secondi consente il punto zero. I punti scaduti da più di 15 secondi sono marcati mancanti, mai ricostruiti dalla cache. Scadenze a 0, 5, 10, 15, 20, 30, 45, 60, 120, 360, 720 e 1440 minuti. I 15 e i 30 minuti sono ipotesi da confrontare in più giornate usando ultimo pacchetto e frequenza prima e dopo ciascun punto. La sola perdita di segnale non prova il passaggio in standby.

### Confronto delle condizioni

| Fase | Preparazione | Durata |
|---|---|---|
| `baseline` | Adattatore fisicamente assente, stesse sorgenti energetiche disponibili | 24 ore |
| `passive` | Vgate inserito, nessuna app o connessione attiva, registro passivo | 24 ore |
| `integrated` | Vgate e integrazione HA nell'uso normale, diagnostica desiderata abilitata | 24 ore |
| `charge` | Ciclo di ricarica, annotare inizio e fine, indicare il sensore di potenza | Fino a stop, massimo 24 ore |
| `wake` | Osservazione separata per gli eventi A-F | Fino a stop, massimo 24 ore |

In tutte le prime tre fasi è bloccato anche il servizio attivo di questa voce. Le fasi passive e integrate condividono il medesimo osservatore, perché in modalità manuale non partono letture periodiche. Sono due condizioni documentate, non una misura dell'effetto di un polling periodico. Ripetere con Veepeak per un confronto omogeneo. Mantenere comparabili SOC iniziale, temperatura, uso delle porte, distanza dal proxy, preclimatizzazione e altri accessi. Annotare le differenze esternamente. Se si sposta l'auto, terminare la fase. Il componente non controlla eventuali altre app.

Durante `charge` l'unico test attivo consentito nella fase è `charging29` con `parked_charging`, conferma esplicita, potenza positiva recente della wallbox in `station_power_sensor` e medesimo sensore JK. Nessun tentativo a carica finita. Per osservare il ritorno a riposo usare soltanto il registro passivo.

### Dati e limiti

- I campi facoltativi sono `aux` in V, `soc` in %, `power` in W, `dcdc` ed `ecu` come sensori binari. Usare sorgenti già disponibili e indipendenti. Non usare l'ultima ATRV o una lettura OBD conservata come misura continua. Il riepilogo ignora dati ripristinati e campioni antecedenti all'avvio. L'orario del rapporto HA non garantisce la freschezza della misura fisica.
- Il registro consulta gli stati HA e la disponibilità locale ogni 5 secondi. Nessun aggiornamento forzato. Brevi interruzioni o impulsi fra due controlli possono sfuggire. I fronti spento-acceso delle sorgenti DC/DC ed ECU sono indizi da esaminare, senza attribuzione automatica alla chiavetta. Si confrontano minimi e massimi della tensione e differenze del SOC. Nessuna conversione della tensione in corrente.
- `cache` riporta l'ultimo dato del gestore HA, anche se vecchio. `radio.proxy` conteggia i pacchetti effettivamente inoltrati durante la fase dalla sorgente indicata. `radio.other` aggrega le altre sorgenti, senza sommarle al proxy. L'RSSI è riferito all'ultimo pacchetto con data, anche se non più recente. Nessun annuncio recente per almeno 120 secondi dopo una ricezione dal proxy, con osservazione continua, può suggerire inattività radio a bassa attendibilità. Un BLE visibile è compatibile con il basso consumo.
- `received_hz` è il numero di ricezioni del proxy diviso per la finestra osservata. Filtri, latenza e perdite impediscono di identificarlo con la frequenza trasmessa. `changes` conta variazioni di impronta del contenuto grezzo, oppure dei dati aggregati quando `raw` è falso. Nessuna esportazione del contenuto radio. Se il backend non fornisce il callback per pacchetto, il flusso è indisponibile, restano cache e stati. Le finestre interrotte non forniscono Hz.
- Gli stati `adapter` e `vehicle` sono separati. Le 18 entità diagnostiche facoltative espongono anche i tempi dall'ultimo collegamento, gli esiti, i contatori e gli indizi radio. Si abilitano singolarmente dalla pagina dispositivo. La durata BLE è approssimata dal completamento di connect alla chiusura software. La durata della sessione include preparazione e rilascio. Le statistiche delle connessioni riguardano esclusivamente questa integrazione.

## Risveglio, una causa per prova

Avviare una fase `wake` dopo aver concluso la finestra passiva. Osservare prima lo stato iniziale. Marcare l'evento subito prima dell'azione fisica. Usare prove separate, lasciando tornare l'auto a riposo fra le prove. Se le porte si sbloccano automaticamente o il segnale non era mai scomparso, indicare il risultato come ambiguo.

```yaml
action: obd_ble.twingo_lab
data:
  config_entry_id: ID_VOCE_TWINGO
  operation: event
  event: A
```

| Evento | Azione | Riscontro |
|---|---|---|
| A | Sbloccare senza aprire | Prima ricezione successiva |
| B | Aprire la porta | Distinguere dallo sblocco |
| C | Accendere il quadro | Misurare il ritardo radio |
| D | Singolo tentativo GATT autorizzato | Tempo di connessione, eventuali errori |
| E | Avviare una ricarica normale | Verificare anche la wallbox |
| F | Disconnessione confermata dopo D | Ritorno al silenzio osservabile |

D e F sono automatici **solo in risposta alla seguente azione manuale autorizzata** con JK stabile e slot libero. Non impostare le altre conferme. Sono escluse sottoscrizioni GATT, comandi ELM, prove estese e riconnessioni. Se HA non vede una destinazione connettibile, registrare l'impossibilità di provare il risveglio. Non forzare l'associazione o la scansione. Un tentativo per fase.

```yaml
action: obd_ble.twingo_test
data:
  config_entry_id: ID_VOCE_TWINGO
  bms_sensor: sensor.esempio_runtime_jk
  probe: gatt
  wake_authorized: true
```

I tempi partono dal marcatore. La prima ricezione BLE non misura direttamente il risveglio dell'elettronica. Il tempo al silenzio include 120 secondi di osservazione. L'assenza di tempi di connessione per gli eventi passivi è intenzionale. Esportare prima di cambiare adattatore.

## Arresto, esportazione e ripresa

Per arrestare anticipatamente usare la stessa azione sotto con `operation: stop`. L'esportazione non interrompe la raccolta.

```yaml
action: obd_ble.twingo_lab
data:
  config_entry_id: ID_VOCE_TWINGO
  operation: export
```

La risposta contiene `report` JSON e `markdown`. Il componente conserva localmente le ultime 8 fasi e 64 sessioni per voce. La sostituzione mantiene il registro e azzera le statistiche correnti. Un riavvio riprende la fase segnalando la lacuna. Salvataggi differiti ai punti di misura, agli eventi e circa ogni cinque minuti. L'ultima parte può andare persa in caso di arresto improvviso. La rimozione della voce elimina il registro. Non pubblicare dati privati.

Da computer, con Python 3.11 o successivo nella radice del pacchetto estratto, salvare la risposta come JSON e usare un prefisso libero.

```sh
python3 scripts/twingo_lab.py --input risposta.json --out rapporti/prova
python3 scripts/twingo_lab.py --simulate --out rapporti/esempio
```

Il secondo comando produce solo dati sintetici con etichetta SIMULAZIONE. Il primo conserva l'origine del registro.

## Decisione sull'installazione permanente

Richiedere più prove fisiche ripetibili con BLE, ELM e letture Renault affidabili, ritorno autonomo all'inattività, risveglio coerente e assenza di anomalie del JK, della batteria o delle centraline rispetto al controllo. Se le fonti sono insufficienti, se mancano le finestre di confronto o se il proxy ha perso copertura, l'esito resta indeterminato. In presenza di problemi sospendere le prove. **I circa 34 mA in funzione e 3 mA in standby sono valori nominali dichiarati per il Vgate. Senza misurazioni fisiche della corrente non è possibile certificare i consumi reali né confermare definitivamente il raggiungimento dei 3 mA.**
