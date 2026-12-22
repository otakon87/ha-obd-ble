# Twingo III Electric 22 kWh · prova locale 0.3.1a7

**Ambito della guida · 22 dicembre 2026.** La procedura riguarda esclusivamente il codice 0.3.1a7 presente in questo ramo. Se l’installazione riporta 0.4.0rc1 o espone azioni ulteriori, conservare i sorgenti installati e confrontare il relativo schema prima di intervenire. Copiare questa cartella sopra una versione più recente sarebbe un downgrade. Vedere [istruzioni di progetto](../AGENTS.md).

**Versione sperimentale in sola lettura.** La 0.3.1a7 consente una singola lettura manuale a quadro spento soltanto durante una ricarica AC confermata, con controllo della potenza istantanea della wallbox. La 0.3.1a5 ha già la prova manuale `charging11`. La 0.3.1a6 aggiunge `charging29`, per confrontare i dati del caricatore di bordo (BCB), della centralina veicolo (EVC) e del controller batteria (LBC) durante una sola connessione. Entrambe le prove di ricarica attendono il primo riscontro sulla vettura. Nessuna azione automatica al collegamento della presa.

## Aggiornamento dalla 0.3.1a6

Salvare la diagnostica precedente e la cartella di backup fuori da `custom_components`. Sostituire `custom_components/obd_ble` con quella della 0.3.1a7 e riavviare solo Home Assistant Core. **Mantenere la voce Twingo esistente**. Le 35 entità mantengono le proprie chiavi. Lasciare riprendere la trasmissione del JK BMS prima di iniziare. Non serve modificare ESPHome. Per tornare alla 0.3.1a6 ripristinare la cartella precedente e riavviare Core.

## Prima prova di ricarica

1. Usare l'adattatore già collaudato. Per un adattatore nuovo fare prima la verifica dedicata in una sessione separata. Chiudere le altre applicazioni OBD.
2. Attendere una normale ricarica AC già attiva. Lasciare la Twingo ferma in P con freno di stazionamento inserito. Il quadro può restare spento e le porte chiuse. Non avviare o modificare la ricarica per il test.
3. Controllare che il sensore numerico JK si aggiorni regolarmente da almeno un minuto e che lo slot BLE sia libero. Per la prova a quadro spento controllare anche la wallbox. Deve indicare ricarica attiva e potenza positiva. Identificare un sensore dedicato alla potenza istantanea erogata in W o kW. Sono esclusi il limite in ampere, l'energia cumulata, l'assorbimento domestico e le medie mobili.
4. In **Strumenti → Azioni** scegliere **Prova Twingo Electric**. Selezionare la voce Twingo, il sensore JK e **Ricarica AC in corso, rete e batteria a 11 e 29 bit** (`charging29`). Disattivare prova estesa e riconnessione. Usare una sola delle due conferme sotto descritte. I dati del quadro sono facoltativi.
5. Eseguire una volta. Salvare la risposta, verificare la disconnessione, il ripristino del protocollo se c'è stato il passaggio a 29 bit, lo slot e il JK per almeno due minuti. In caso di problemi non lanciare una seconda prova. Nessun comando avvia, interrompe o regola la carica.

### Conferme alternative

- **Quadro spento durante la ricarica AC** — selezionare solo `parked_charging` e indicare il sensore `station_power_sensor`. Omettere il valore manuale `station_power_w`. Lo slot deve risultare libero. La potenza deve restare positiva, entro 25 kW e aggiornata entro 20 s. Il campione iniziale viene usato come riferimento. Lo stato di ricarica e la posizione P sono confermati dalla persona che lancia la prova. Il solo dato di potenza non accerta queste condizioni.
- **Quadro acceso** — conservare la conferma `stationary`. Omettere il sensore wallbox. Nelle prove di ricarica è possibile indicare la potenza realmente misurata in watt in `station_power_w`. Le altre prove richiedono sempre il quadro acceso. Con la 0.3.1a6 e precedenti è disponibile soltanto questa conferma.

Esempio per la sola ricarica a quadro spento. Sostituire gli identificatori di esempio e confermare solo se le condizioni sono effettive.

```yaml
action: obd_ble.twingo_test
data:
  config_entry_id: ID_DELLA_VOCE_TWINGO
  bms_sensor: sensor.tempo_di_funzionamento_jk
  station_power_sensor: sensor.potenza_istantanea_wallbox
  parked_charging: true
  probe: charging29
  extended: false
  reconnect: false
```

La prova a quadro spento interroga per primo il caricatore di bordo. Un silenzio o un rifiuto della prima lettura ferma la prova. Potenza BCB nulla, negativa o non valida, rete assente o tipo di rete incompatibile interrompono le interrogazioni con `charge_unconfirmed`. Il controllo della wallbox usa solo lo stato già disponibile in Home Assistant. Se la potenza non è più valida durante la lettura, `station_stop` interrompe la prova e libera la connessione. Il controllo JK rimane indipendente. Il limite complessivo resta di 14 richieste, con una sola connessione. Nessun monitoraggio periodico del veicolo.

### Come leggere il risultato della ricarica

| Campo | Interpretazione |
|---|---|
| `charging.mains_w`, `charging.mains_type` | Potenza attiva di rete in W e tipo di alimentazione segnalato dal BCB. `ac_single` indica monofase, `ac_three` trifase. |
| `charging.phase1_a`, `charging.pilot_pct` | Corrente efficace della sola fase 1 e duty cycle del pilota. Non moltiplicare per tre né dedurre la potenza assorbita dal duty cycle. |
| `charging.mains_present` | Indicazione sperimentale della presenza di tensione di rete, esclusiva di `charging29`. Il segnale non basta a confermare il trasferimento di energia. |
| `comparison.mains_w` | Usa il campione iniziale della wallbox oppure il riferimento manuale a quadro acceso. Lo scarto è il dato BCB meno il riferimento esterno. Senza risposta BCB, misura e scarto restano nulli. |
| `checks.dc_w_signed`, `checks.lbc_dc_w_signed` | Prodotti in watt di tensione e corrente rispettivamente EVC e LBC. Ogni coppia deve provenire dalla stessa centralina nella stessa sessione, entro 5 s. Il secondo prodotto richiede `charging29`. |
| `checks.lbc_minus_evc_v`, `checks.lbc_minus_evc_abs_a` | Differenze tra le due fonti sulla tensione e sui moduli delle correnti, quando disponibili. Sono campioni sequenziali. Il verso della corrente resta da verificare. |
| `station_guard` | Solo a quadro spento. Potenza della wallbox iniziale e finale in watt e indicazione di arresto per perdita del riferimento. |
| `diagnostic_timestamps` | Orari UTC delle misure riservate alla diagnostica. Per le misure esposte in HA usare `timestamps`. |

La soglia di 5 secondi è una scelta prudenziale del software. In caso di superamento, `charging.evc_power_omitted` o `charging.lbc_power_omitted` riporta `sample_gap`. Una misura assente non viene sostituita da zero, da una misura precedente o dal riferimento esterno. Una singola acquisizione non permette di stimare il rendimento della ricarica o i kWh accumulati. I campi BCB e la nuova corrente LBC restano diagnostici.

## Entità della batteria

| Entità LBC introdotte nella 0.3.1a5 | Numero | Prove che le aggiornano |
|---|---:|---|
| SOC utente LBC 29 bit | 1 | `battery29`, `quick29`, `cells29`, `charging29` |
| Tensione cella 1, sonda 1, minimo, massimo e scarto celle | 5 | `battery29`, `quick29`, `cells29` |
| SOH LBC e tensione pacco | 2 | `battery29`, `quick29`, `charging29` |
| Celle 2–6 e sonde 2–4 | 8 | `cells29`, risposte osservate, posizione fisica da verificare |

Nelle prove a veicolo fermo con la Veepeak, le letture `battery29` e `cells29` sono riuscite e il JK ha continuato a trasmettere. A tre livelli di carica ravvicinati il SOC EVC arrotondato per eccesso è coinciso con il quadro. La regola rimane da verificare durante la ricarica. Le due letture del SOH LBC differiscono di un passo di misura. La stima assoluta richiede ancora un confronto indipendente.

Il SOC standard ha restituito zero in entrambe le sessioni con batteria parzialmente carica. Le prove a 11 bit escludono `015B`, `019A` e la famiglia `2290xx`. Il SOC ora proviene da `222002` sulla centralina EVC. La cronologia precedente rimane intatta. Al passaggio dalla a1 il sensore riparte da sconosciuto. La chiave dell'entità è rimasta la stessa, quindi il suo ID può ancora contenere `soc_obd`. Controllare l'attributo `obd_source`. Il SOC utente LBC a 29 bit (`18DADBF1/229002`) rimane distinto dal SOC EVC (`7E4/222002`) e dalla precedente ipotesi LBC a 11 bit (`79B/2101`). Il ruolo del SOC EVC come SOC interno resta da confermare. Evitare automazioni di ricarica durante il collaudo.

## Quale prova scegliere

**Con un nuovo adattatore** scegliere prima **Solo adattatore BLE ed ELM327**, con prova estesa e riconnessione disattivate. Seguire la [guida per Veepeak e Vgate, inclusa la sostituzione senza perdere le entità](TWINGO_ADATTATORI.md). Dopo una verifica positiva e con JK stabile la prima prova veicolo consigliata è **Batteria LBC a 29 bit**. Se non si seleziona alcuna prova mirata viene usato il piano a 11 bit. Vedere [fonti, formule e interpretazione](TWINGO_FONTI.md).

| Prova mirata (`probe`) | Estesa (`extended`) | Massimo | Obiettivo |
|---|---|---|---|
| `adapter` | No | 0 richieste ECU | ATI e lettura della tensione ATRV |
| Nessuna (`none`) | No | 8 | Quadro, EVC e PEB a 11 bit |
| Nessuna (`none`) | Sì | 14 | Include i gruppi 2101 e 2104 della LBC a 11 bit |
| `battery29` | No | 12 | Cinque riferimenti a 11 bit e sette letture batteria a 29 bit |
| `quick29` | No | 9 | Autonomia e SOC EVC, poi le stesse sette letture LBC |
| `cells29` | No | 14 | SOC EVC e LBC, estremi LBC, sei celle e quattro sonde |
| `charging11` | No | 11 | Rete e batteria durante una ricarica AC già in corso |
| `charging29` | No | 14 | EVC, BCB e LBC durante una ricarica AC. Include i due SOC e SOH. Esclude chilometraggio, PEB, celle e temperature. |

Le prove mirate sono alternative. Attendere la verifica dello slot e della continuità del JK prima di qualsiasi altra sessione. I campi specifici di ricarica BCB restano nella diagnostica. Nessun piano viene eseguito automaticamente.

## Installazione e ripristino

1. Eseguire un backup di Home Assistant. Se è già presente `obd_ble`, salvare la vecchia cartella fuori da `custom_components`. Disabilitare eventuali voci che interrogano lo stesso adattatore. Il dominio è condiviso con il progetto originale.
2. Estrarre lo ZIP su computer. Anche lo ZIP del branch GitHub va bene. Copiare **solo** la cartella `custom_components/obd_ble` in `/config/custom_components/`. Verificare che il percorso risultante sia `/config/custom_components/obd_ble/manifest.json`, versione `0.3.1a7`. Evitare sovrapposizioni di versioni. Nessun aggiornamento ESPHome o installazione HACS.
3. Riavviare Home Assistant Core in una finestra adatta. Durante il riavvio HA interrompe temporaneamente la raccolta degli stati. Attendere la ripresa stabile del JK BMS. Non riavviare il nodo ESP32.
4. Solo alla prima installazione, in **Impostazioni → Dispositivi e servizi → Aggiungi integrazione** cercare **OBD BLE Vehicle Monitor**, scegliere l’adattatore BLE e inserire il nome Twingo. Selezionare espressamente **Renault Twingo III Electric 22 kWh (sperimentale, solo test manuale)**. Gli altri profili si connettono automaticamente.
5. Con la Twingo non partono scansioni dedicate, connessioni, polling o letture VIN alla configurazione, alla ricezione degli annunci o al riavvio. Le 35 entità inizialmente sconosciute sono normali. L'azione amministrativa è l'unico avvio previsto. Non usare il REPL, il banco generico o un'automazione periodica.
6. Per tornare indietro attendere la fine della prova, disabilitare o rimuovere la voce Twingo, ripristinare la cartella precedente oppure togliere la cartella appena aggiunta se non ci sono altre voci. Riavviare Core. Se necessario ripristinare il backup. Non modificare i file interni di Home Assistant.

## Una sessione da fermo

- Prima di accendere il quadro, individuare un sensore **numerico del JK BMS** che invia dati ogni pochi secondi, preferibilmente il tempo di funzionamento totale, se disponibile. Verificare per almeno un minuto che la cadenza sia regolare. Usare `last_reported`, che include anche valori invariati. Evitare stati ripristinati o sensori lenti. L'integrazione controlla il sensore scelto, non può accertare da sola che appartenga al JK.
- Controllare che lo slot del proxy sia libero e che altre app non usino lo stesso adattatore. Lasciare invariate la scansione passiva e le connessioni del nodo. Un annuncio BLE con FFF0 o 18F0 non prova la connettività GATT. Home Assistant sceglie il percorso BLE tra quelli disponibili.
- Auto ferma in P, freno di stazionamento inserito, nessuna manovra. Quadro acceso salvo la specifica prova di ricarica a quadro spento descritta sopra. Annotare ora, SOC, autonomia, chilometraggio e stato di ricarica visibili. Non usare su strada né per provare a risvegliare il veicolo.
- In **Strumenti → Azioni** (oppure **Strumenti per sviluppatori → Azioni**) scegliere **Prova Twingo Electric** (`obd_ble.twingo_test`). Selezionare la voce Twingo e il sensore numerico JK. Compilare i tre riferimenti facoltativi del quadro, lasciando vuoti quelli non visibili. Confermare solo la condizione effettiva del quadro e della vettura.
- Solo se la prova mirata è impostata su **Nessuna**, per una singola acquisizione estesa selezionare **Includi anche corrente, temperature e SOC utente LBC** ed eseguire una volta. Si fanno al massimo 14 richieste. Se l'opzione è disattivata si fanno al massimo 8 richieste, con autonomia, SOH e il candidato SOC EVC. Non serve fare entrambe le prove.
- Conservare la risposta dell'azione. La diagnostica scaricabile dalla voce dell'integrazione include l'ultima prova in memoria, sovrascritta alla successiva e persa al riavvio. Salvare prima di riavviare. Non rendere pubblici i file. Contengono orari, distanze e dati dell'auto. Verificare anche i metadati aggiunti da HA prima di condividerli.
- Controllare subito `disconnect`, disponibilità dello slot e andamento del JK per almeno due minuti. In caso di interruzioni, anomalie del veicolo o rilascio incerto, non riprovare. Attendere l'arresto della sessione, scollegare fisicamente l’adattatore se necessario e verificare il recupero del JK. Una volta spento il quadro, osservare il normale ritorno a riposo senza inviare altre interrogazioni. Il silenzio della radio non certifica il sonno delle ECU.
- Se la ricarica è già in corso, annotare potenza e stato osservati sul veicolo. Non dedurre la ricarica dal segno della corrente. Non è previsto alcun comando di ricarica.

### Quali osservazioni aiutano di più

La prima verifica utile è un confronto a un livello di carica diverso dal precedente. Alla successiva occasione, ripetere a un altro SOC. Se l'auto sta già caricando, registrare anche potenza della colonnina e ora, senza avviare o interrompere una carica per il test. La potenza di rete comprende le perdite. Per il SOH serve un riferimento indipendente, ad esempio un rapporto diagnostico dell'officina. Per chi assiste a distanza bastano inizialmente i dati del quadro e lo stato di carica. L'azione restituisce direttamente gli esiti, senza necessità di un'app OBD sul telefono.

### Interpretazione del risultato

| Campo | Come usarlo |
|---|---|
| `stage`, `status` | Fase raggiunta e risultato. `ok` indica decodifica completa del piano scelto. `partial` indica letture mancanti o rifiutate. `no_values` indica assenza di valori veicolo validi. |
| `adapter.gatt`, `transcript` | Caratteristiche selezionate dalle proprietà GATT, comandi AT e righe CAN esadecimali ricevute con prompt completo. Eco, prompt, testo non ammesso e altri ID vengono filtrati. Un timeout può lasciare la richiesta senza risposta nel registro. |
| `reads` | TX, RX previsto, richiesta, ora UTC, stato ed eventuale payload privo di servizio e identificatore. `incomplete` può indicare un errore prima dell'invio, anche nell'impostazione dell'header. |
| `comparison` | Per ciascun riferimento inserito, `dashboard` è il quadro, `measured` il dato di questa prova e `delta` il dato meno il quadro, in km o punti percentuali. Un valore mancante produce `null`. Non si usa il quadro per riempire un sensore. |
| `not_attempted` | Richieste del piano scelto che non hanno raggiunto la fase di interrogazione. Una riga `incomplete` può anche indicare un mancato invio. |
| `probe_values` | Letture sperimentali della prova mirata. Le letture LBC associate alle entità e accettate hanno un orario in `timestamps` e aggiornano le entità e `last_valid`. I campi BCB restano separati. |
| `checks` | Differenze tra LBC a 29 bit ed EVC in punti percentuali, tra LBC e PEB in V e scarto celle in mV se coerenti. In ricarica, potenza DC firmata in W solo con tensione e corrente della stessa prova. |
| `protocol` | Dopo il passaggio a 29 bit, `restored` indica conferma ELM del ritorno a 11 bit. Con `unconfirmed`, fermarsi e controllare il registro. |
| `flow_control` | Per le letture LBC a 11 bit, `restored` indica il ritorno alla modalità ELM predefinita. Con `not_ready` o `custom` controllare il registro e la disconnessione. |
| `values`, `timestamps` | Campioni validi della prova. Le entità conservano l'ultimo campione valido con `sampled_at`, `in_last_test` e `verified: false`. Dopo un riavvio, il ripristino dipende dallo stato salvato da HA. La tensione ATRV da sola non aggiorna l'ora dell'ultima lettura veicolo. |
| `bms` | `healthy_at_end` richiede un valore numerico recente. `reported_during_test` indica un nuovo rapporto dall'inizio della prova. Se è falso, controllare la cronologia prima di concludere che ci sia stata una perdita di dati. |
| `disconnect` | `ok` indica che la pulizia software è terminata. `unconfirmed` impone una verifica sul proxy anche se `status` è positivo. |

Il tentativo iniziale dura fino a 12 s per GATT. Per impostazione predefinita non viene ripetuto. `reconnect` consente un solo nuovo tentativo prima dei comandi e sotto controllo JK e slot. La pausa successiva cresce da 120 a 960 s dopo insuccessi consecutivi. Restano i limiti di 3 s per richiesta OBD, almeno 250 ms tra interrogazioni, 40 s complessivi più 4 s per chiudere. Per i dettagli vedere [connessione e diagnostica](TWINGO_ADATTATORI.md).

Il controllo BMS precede il collegamento e ogni lettura, con verifica anche durante le attese ogni secondo. Stato non numerico, ripristinato, assente o più vecchio di 20 s causa rifiuto o arresto (`bms_stop`). Un'interruzione breve può non essere rilevata. Il controllo non riserva lo slot e non garantisce continuità radio.

Nelle prove veicolo, ELM con reset, eco disattivato, header visibili e protocollo 6, CAN 11 bit a 500 kbit/s. Si richiede un'identificazione ATI ELM327 o STN e conferma di ATSH e ATCRA. Filtro RX anche in software. Lista chiusa di letture 21 e 22 in esadecimale. Nessuna scansione di DID, sessione diagnostica estesa, accesso di sicurezza, scrittura ECU, cancellazione guasti, mantenimento in vita o VIN. Il controllo di flusso ISO-TP per LBC richiede l'indirizzo 79B. Dopo aver impostato ATSH e ATCRA, la versione estesa configura l'adattatore con `ATFCSH79B`, `ATFCSD300010` (pausa richiesta di 16 ms fra frame) e `ATFCSM1`. Serve conferma di ogni comando prima della richiesta 21. Al termine si invia `ATFCSM0` se la connessione e il JK sono ancora disponibili. In caso di timeout, annullamento o errore non si insiste. Ogni sessione veicolo inizia con ATZ. Compatibilità da verificare con l'adattatore reale.

Le prove `battery29`, `quick29`, `cells29` e `charging29` passano, dopo i riferimenti a 11 bit, al protocollo 7 con `ATSP7`, `ATCP18`, `ATSHDADBF1` e filtro `ATCRA18DAF1DB`. Sono accettate solo risposte con l’indirizzo previsto. Tutti i nuovi dati attesi stanno in un singolo frame. Il ritorno a `ATSP6` è condizionato al collegamento e alla salute del JK. Una perdita BLE, un timeout o un arresto per JK possono lasciare il protocollo a 29 bit. Non continuare in automatico. Ogni nuova prova veicolo inizializza comunque l’adattatore a 11 bit.

Il primo `NO DATA` sulla sonda iniziale interrompe la prova. In seguito si salta il resto della centralina silenziosa. Solo sull'EVC che ha già risposto positivamente è permesso provare un DID differente dopo un singolo silenzio. Due silenzi consecutivi terminano sempre la prova. Un silenzio può indicare un identificatore assente o un'auto a riposo. Non forzare nuovi tentativi. I rifiuti 11, 12 e 31 vengono registrati e si passa alla lettura seguente. Gli altri NRC, incluso 78 senza positivo nello stesso scambio, fermano la prova. Timeout, frame indecifrabile, errore di bus o disconnessione interrompono il ciclo. Lunghezza o plausibilità errate scartano il singolo valore.

In `cells29`, se una cella o una sonda viene rifiutata con NRC 11, 12 o 31 o il suo valore è fuori intervallo, si saltano i successivi identificatori della stessa serie. Un `NO DATA` sulla LBC interrompe le richieste alla LBC. Le letture saltate appaiono in `not_attempted`.

Lo scarto è calcolato come (massimo LBC − minimo LBC) × 1000 in mV usando esclusivamente la prova attuale. Se manca un estremo, lo scarto precedente conserva data e valore con `in_last_test: false`. Se gli estremi sono invertiti o una delle celle lette esce dai limiti, `checks.inconsistent_cells` segnala che le tensioni restano solo nella diagnostica. Le misure sono sequenziali e possono variare con il carico. Nessuna diagnosi di guasto o bilanciamento sulla base di questo dato.

## Fonti e protocollo

Indirizzi TX → RX dalla tabella [Twingo di ZoeWeb](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2/_Ecus.csv). I campi From e To del CSV sono rispettivamente RX e TX dal punto di vista del tester. Le directory [ZoeWeb](https://github.com/pjpetrov/zoeweb/tree/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2) e [CanZE](https://github.com/fesch/CanZE/tree/e9554a6081187b034ff79d032e2eaeb94c1206b1/app/src/main/assets/Twingo_3_Ph2) hanno gli stessi blob per questa variante. Sono una sola evidenza. Nessuna include file di campi dedicati a LBC o EVC. I file generali non colmano la lacuna.

Formule sui soli byte dati, ordine big-endian. U indica un intero senza segno big-endian. Le posizioni partono da zero. Le soglie in codice sono controlli di plausibilità scelti per il test. Tutti i segnali sono sperimentali. Gli scarti sul quadro si riferiscono a una sola auto e a una sola condizione di carica.

| TX → RX | Richiesta | Dato e formula | Evidenza |
|---|---|---|---|
| 743 → 763 | 220207 | Contachilometri U24 km | Twingo, TDB_Fields.csv e caso OBDb 2023 |
| 743 → 763 | 222006 | Tensione quadro U16 / 1000 V | Twingo, TDB_Fields.csv |
| 7E4 → 7EC | 223451 | Autonomia U16 km | EVC Zoe, coincidenza col quadro nella prima prova estesa |
| 7E4 → 7EC | 223206 | SOH U8 % | EVC Zoe, risposta osservata, significato da confermare |
| 7E4 → 7EC | 222002 | SOC EVC U16 / 50 % | EVC Zoe e WiCAN R110, risposta osservata con a4 |
| 75A → 77E | 2270D7 | Tensione HV vista dal PEB U16 / 2 V | Twingo, PEB_Fields.csv |
| 75A → 77E | 22703C | Totalizzatore EVC U24 km | Twingo, PEB_Fields.csv, scarto osservato di +1 km |
| 75A → 77E | 22700C | Temperatura inverter U24 / 512 − 40 °C | Twingo, PEB_Fields.csv |
| 7E4 → 7EC | 223203 | Tensione pack U16 / 2 V | Estesa e ricarica, EVC Zoe e OVMS |
| 7E4 → 7EC | 223204 | Corrente (U16 − 32768) / 4 A | Estesa e ricarica, Zoe _Fields.csv, WiCAN e OVMS |
| 7E4 → 7EC | 222001, 2233F2 | Supporto e massima HV, ciascuna U8 − 40 °C | Solo estesa, EVC Zoe |
| 79B → 7BB | 2101 | Su 45 byte, SOC utente U32 all'indice 34 / 10000 %, corrente (U16 all'indice 0 − 5000) / 10 A | Solo estesa, LBC Zoe |
| 79B → 7BB | 2104 | Su 75 byte, minima, media e massima U8 agli indici 72, 73, 74 − 40 °C | Solo estesa, LBC Zoe |

Le dimensioni LBC sono ipotesi ricavate dall'ultimo bit descritto nei file della Zoe, tolti i due byte di risposta 61 e gruppo. Una lunghezza diversa rimane nel registro senza produrre valori. Si controlla che minima ≤ media ≤ massima. Lo zero SOC viene escluso in via prudenziale, anche se l'auto fosse realmente scarica. Una corrente zero correttamente codificata rimane ammessa. Non dedurre se l'auto è in carica dal segno della corrente.

**Fonti consultate**

- [OBDb Twingo 2023](https://github.com/OBDb/Renault-Twingo/tree/93938c73acdf09b66fc127bc75ea55c837f29224/tests/test_cases/2023) e [OBDb SAEJ1979](https://github.com/OBDb/SAEJ1979/blob/1abdef6ae0c1b9134c8f2a10911a9daa1354649d/signalsets/v3/default.json), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Le risposte 015B e 019A elencate nel caso 2023 non hanno dato misure utilizzabili sulla vettura provata. Nel secondo caso i bit di supporto erano a zero.
- ZoeWeb, [EVC](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE/EVC_Fields.csv), [campi generali](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE/_Fields.csv) e [LBC](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE/LBC_Fields.csv) della prima Zoe. Il tentativo 229002 a 11 bit della 0.3.1a1, tratto da Zoe Ph2, ha dato NO DATA. Le richieste successive alla stessa centralina erano state saltate. Questo non dimostra l'assenza del controller.
- [WiCAN, profilo Zoe R110](https://github.com/meatpiHQ/wican-fw/blob/b44b3998f4ebf7c4b4eeb8ad12df75738de67c10/vehicle_profiles/renault/Renault%20Zoe%20R110.json) e [OVMS, Renault Zoe](https://github.com/openvehicles/Open-Vehicle-Monitoring-System-3/blob/230e2de9956b74dfb92371a4ce6de0aeeabc70b2/vehicle/OVMS.V3/components/vehicle_renaultzoe/src/vehicle_renaultzoe.cpp). Per 223204 il file EVC specifico propone un offset incompatibile con un valore grezzo a 16 bit. La scelta dei campi generali coincide con WiCAN e OVMS. Resta un'ipotesi sulla Twingo.
- [CanZE, comunicazione ELM](https://github.com/fesch/CanZE/blob/e9554a6081187b034ff79d032e2eaeb94c1206b1/app/src/main/java/lu/fisch/canze/devices/ELM327.java) e [ZoeWeb, comunicazione ELM](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/js/device/elm327.js) per la necessità di fissare il destinatario del controllo di flusso.

Il codice originale e le nuove implementazioni restano sotto la licenza MIT inclusa. ZoeWeb (GPL-3.0) e CanZE (GPL-3.0 o successiva) sono riferimenti tecnici. Sono stati consultati singoli fatti di protocollo. Nessun sorgente, tabella importata, fixture originale o database esterno è distribuito con il componente. Le risposte dei test pubblicati sono sintetiche.

## Rapporto di sviluppo e riproduzione

### Risultati 0.3.1a7

Base `010f2e0`. Prove offline di entrambe le conferme su Veepeak e Vgate simulati, con controllo della disponibilità BLE e dei campioni del JK e della wallbox. Testati anche potenza assente o scaduta, assenza di risposta alla prima lettura, rete assente e interruzione durante la fase a 29 bit. Il percorso a quadro spento richiede verifica fisica sulla vettura.

### Risultati 0.3.1a6

Base `b91ee23`. Superati 273 test su Python 3.13, con sei avvisi di deprecazione del banco Bluetooth. Ruff e compilazione controllati. Simulate sette modalità per Veepeak e Vgate su Core 2026.12.2, Python 3.14. Per la ricarica sono state simulate risposte monofase e trifase, correnti di segno opposto, potenza nulla e mancante, rifiuto di un identificatore, dati non plausibili, campioni distanti e arresto per JK. Nessun log privato nel pacchetto. Nessuna prova fisica di ricarica o del Vgate.

### Risultati 0.3.1a5

Base `c9acc3f`. Su Python 3.13 con Home Assistant 2026.2.3 sono passati 254 test e i controlli Ruff e di compilazione. Sei avvisi di deprecazione provengono dal banco Bluetooth. Con Python 3.14 e Core 2026.12.2 sono state simulate sei modalità per ciascun adattatore, incluse verifica delle entità, sostituzione e disconnessione. Le risposte private della sessione a4 hanno riprodotto i 12 valori di `battery29` e il sottoinsieme di nove di `quick29`. Per `cells29` la registrazione non contiene le nuove richieste. Con silenzio simulato sulla seconda cella la prova si arresta dopo sei richieste con esito parziale. Per la prova completa di celle e sonde sono stati usati valori sintetici.

### Risultati 0.3.1a4

La 0.3.1a4 parte da `1c3c552`. Su Python 3.13 con HA 2026.2.3 sono passati 236 test. Gli avvisi di deprecazione provengono dal banco Bluetooth. Ruff e compilazione verificati. Su Core 2026.12.2 con Python 3.14 sono stati simulati separatamente Veepeak e Vgate in modalità adattatore, estesa, batteria e ricarica. Il passaggio da Veepeak a Vgate conserva 19 entità. Nessuna radio reale. Riproducendo le risposte disponibili della Veepeak si ritrovano cinque e sette misure rispettivamente. Le richieste mancanti sono simulate con NO DATA. Il SOC della sessione storica resta sconosciuto.

### Risultati 0.3.1a3

La 0.3.1a3 parte da `6b3c51f`. Verifiche offline con Python 3.13 e Home Assistant 2026.2.3, **174 test superati** e quattro avvisi di deprecazione Bluetooth. Con Python 3.14 e Core 2026.12.2 sono state simulate separatamente la prova estesa, battery29 e charging11, inclusi disconnessione e isolamento dei campi sperimentali. Compatibilità su auto, ritorno a riposo e cambio di protocollo sulla Veepeak restano da provare.

### Risultati 0.3.1a2

La 0.3.1a2 parte dal commit `36047e2`. Base del fork `dcdb435` con piano `4d2a135`, upstream osservato `f23d18d`. La modifica preliminare gestiva TX/RX nella sessione. Mancavano la propagazione dal profilo, la chiave completa della cache nel coordinatore e i test. Corretti anche il caso del primo frame troncato e il controllo della risposta ai comandi di selezione. I profili esistenti conservano la convenzione TX + 8 e la ripetizione singola su NRC 78. Non sono stati provati su veicoli fisici.

| Ambiente | Esito |
|---|---|
| Base Python 3.13 | 64 test superati. Ruff segnalava E501 nel commit preliminare. |
| Python 3.13, requisiti del progetto | 100 test unitari e 49 del componente superati. Ruff e compilazione superati. Avvisi di deprecazione relativi al banco Bluetooth e a pytest-asyncio. |
| Core 2026.12.2, Python 3.14.10 | Configurazione da interfaccia simulata, servizi HA, caricamento sensori, 14 letture, 19 entità valorizzate, diagnostica e scaricamento. Radio, risposte e sensore JK simulati. Dipendenze host Bluetooth, frontend e HTTP isolate. |

Il banco pytest su Python 3.13 usa Home Assistant 2026.2.3. La versione disponibile del plugin pytest non ammetteva Core 2026.12.2. Il test indipendente gira con il pacchetto Core esatto. Usare ambienti separati su Linux dalla radice del progetto. L'installazione delle dipendenze richiede accesso ai pacchetti, le simulazioni non richiedono auto o radio.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements_test.txt
.venv/bin/ruff check .
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q custom_components scripts
.venv/bin/python scripts/package_twingo.py ../pacchetti

python3.14 -m venv ../core-twingo
../core-twingo/bin/python -m pip install -r requirements_twingo_smoke.txt
for model in veepeak vgate_icar_pro_2s; do
    for mode in parked adapter none battery29 quick29 cells29 charging11 charging29; do
        ../core-twingo/bin/python -m scripts.twingo_smoke --model "$model" --probe "$mode"
    done
done
```

La riproduzione locale delle due sessioni precedenti ha recuperato dal registro le misure compatibili, escludendo il falso SOC. Per ricalcolare un file diagnostico o la risposta JSON dell'azione, eseguire `.venv/bin/python scripts/twingo_replay.py percorso/prova.json`. Lo strumento non effettua connessioni. I campioni locali non sono stati inclusi nel fork. I dati precedenti non contengono le nuove richieste, quindi non permettono di ricostruire il SOC mancante.

Per la convalida confrontare SOC, autonomia e distanza con il quadro nello stesso momento, tensione HV con il PEB e temperature con l'ordine minimo ≤ media ≤ massimo. Per SOH e corrente serve un riferimento indipendente. Una risposta positiva da sola non verifica il significato di un campo. Prima di valutare il polling automatico occorrono evidenze di rilascio dello slot, sonno del veicolo e continuità del JK.
