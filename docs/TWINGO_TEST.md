# Twingo III Electric 22 kWh · prova locale 0.3.1a1

**Stato al 14 dicembre 2026** — Il software ha superato le prove simulate. La connessione GATT, gli indirizzi, il significato dei dati sul veicolo, il rilascio dello slot fisico, il sonno delle ECU e la continuità del JK BMS restano da verificare. Usare le letture solo per il collaudo.

## Installazione e ripristino

1. Eseguire un backup di Home Assistant. Se è già presente `obd_ble`, salvare la vecchia cartella fuori da `custom_components`. Disabilitare eventuali voci che interrogano lo stesso adattatore. Il dominio è condiviso con il progetto originale.
2. Estrarre lo ZIP su computer. Anche lo ZIP del branch GitHub va bene. Copiare **solo** la cartella `custom_components/obd_ble` in `/config/custom_components/`. Verificare che il percorso risultante sia `/config/custom_components/obd_ble/manifest.json`, versione `0.3.1a1`. Evitare sovrapposizioni di versioni. Nessun aggiornamento ESPHome o installazione HACS.
3. Riavviare Home Assistant Core in una finestra adatta. Durante il riavvio HA interrompe temporaneamente la raccolta degli stati. Attendere la ripresa stabile del JK BMS. Non riavviare il nodo ESP32.
4. In **Impostazioni → Dispositivi e servizi → Aggiungi integrazione** cercare **OBD BLE Vehicle Monitor**, scegliere la Veepeak e inserire il nome Twingo. Selezionare espressamente **Renault Twingo III Electric 22 kWh (sperimentale, solo test manuale)**. Il modulo propone Chevrolet come scelta iniziale. Gli altri profili si connettono automaticamente.
5. Con la Twingo non partono scansioni dedicate, connessioni, polling o letture VIN alla configurazione, alla ricezione degli annunci o al riavvio. Le 17 entità inizialmente sconosciute sono normali. L'azione amministrativa è l'unico avvio previsto. Non usare il REPL, il banco generico o un'automazione periodica.
6. Per tornare indietro attendere la fine della prova, disabilitare o rimuovere la voce Twingo, ripristinare la cartella precedente oppure togliere la cartella appena aggiunta se non ci sono altre voci. Riavviare Core. Se necessario ripristinare il backup. Non modificare i file interni di Home Assistant.

## Una sessione da fermo

- Prima di accendere il quadro, individuare un sensore **numerico del JK BMS** che invia dati ogni pochi secondi, ad esempio corrente o tensione. Verificare per almeno un minuto che la cadenza sia regolare. Usare `last_reported`, che include anche valori invariati. Evitare stati ripristinati o sensori lenti. L'integrazione controlla il sensore scelto, non può accertare da sola che appartenga al JK.
- Controllare che lo slot del proxy sia libero e che altre app non usino la Veepeak. Lasciare invariate la scansione passiva e le connessioni del nodo. Un annuncio BLE con FFF0 non prova la connettività GATT. Home Assistant sceglie il percorso BLE tra quelli disponibili.
- Auto ferma in P, freno di stazionamento inserito, quadro acceso, nessuna manovra. Annotare ora, SOC, autonomia, chilometraggio e stato di ricarica visibili. Non usare su strada né per provare a risvegliare il veicolo.
- In **Strumenti per sviluppatori → Azioni**, scegliere **OBD BLE Vehicle Monitor → Prova Twingo Electric** (`obd_ble.twingo_test`). Selezionare la voce Twingo, il sensore del JK e confermare la condizione stazionaria. Eseguire **una volta**. La modalità base fa al massimo 7 richieste. Se si vogliono raccogliere anche SOH, autonomia e temperature batteria nella stessa sessione, attivare **Includi anche le ipotesi Zoe** prima di partire. Sono al massimo 14 richieste complessive.
- Conservare la risposta dell'azione. La diagnostica scaricabile dalla voce dell'integrazione include l'ultima prova in memoria, sovrascritta alla successiva e persa al riavvio. Salvare prima di riavviare. Non rendere pubblici i file. Contengono orari, distanze e dati dell'auto. Verificare anche i metadati aggiunti da HA prima di condividerli.
- Controllare subito `disconnect`, disponibilità dello slot e andamento del JK per almeno due minuti. In caso di interruzioni, anomalie del veicolo o rilascio incerto, non riprovare. Attendere l'arresto della sessione, scollegare fisicamente la Veepeak se necessario e verificare il recupero del JK. Una volta spento il quadro, osservare il normale ritorno a riposo senza inviare altre interrogazioni. Il silenzio della radio non certifica il sonno delle ECU.
- Se la ricarica è già in corso, annotare potenza e stato osservati sul veicolo. Non dedurre la ricarica dal segno della corrente. Non è previsto alcun comando di ricarica.

### Interpretazione del risultato

| Campo | Come usarlo |
|---|---|
| `stage`, `status` | Fase raggiunta e risultato. `ok` indica decodifica completa del piano scelto. `partial` indica letture mancanti o rifiutate. `no_values` indica assenza di valori veicolo validi. |
| `fff0`, `transcript` | Caratteristiche selezionate dalle proprietà GATT, comandi AT e righe CAN esadecimali ricevute con prompt completo. Eco, prompt, testo non ammesso e altri ID vengono filtrati. Un timeout può lasciare la richiesta senza risposta nel registro. |
| `reads` | TX, RX previsto, richiesta, ora UTC, stato ed eventuale payload privo di servizio e identificatore. `incomplete` può indicare un errore prima dell'invio, anche nell'impostazione dell'header. |
| `values`, `timestamps` | Campioni validi della prova. Le entità conservano l'ultimo campione valido con `sampled_at`, `in_last_test` e `verified: false`. Dopo un riavvio, il ripristino dipende dallo stato salvato da HA. La tensione ATRV da sola non aggiorna l'ora dell'ultima lettura veicolo. |
| `bms` | `healthy_at_end` richiede un valore numerico recente. `reported_during_test` indica un nuovo rapporto dall'inizio della prova. Se è falso, controllare la cronologia prima di concludere che ci sia stata una perdita di dati. |
| `disconnect` | `ok` indica che la pulizia software è terminata. `unconfirmed` impone una verifica sul proxy anche se `status` è positivo. |

La prova usa un solo tentativo BLE e solo il servizio FFF0. Il client Bleak è ottenuto al momento della connessione per usare il gestore HA anche con un proxy. HA può registrare un avviso sulla mancata chiamata a `establish_connection`. La scelta evita i tentativi aggiuntivi per errori transitori. Limiti di 12 s per GATT, 3 s per la risposta OBD, 40 s per la sessione più 4 s per la disconnessione, intervallo di almeno 250 ms tra interrogazioni. Blocco condiviso e pausa di 120 s dopo ogni tentativo, in memoria. Non sono previste riconnessioni automatiche.

Il controllo BMS precede il collegamento e ogni lettura, con verifica anche durante le attese ogni secondo. Stato non numerico, ripristinato, assente o più vecchio di 20 s causa rifiuto o arresto (`bms_stop`). Un'interruzione breve può non essere rilevata. Il controllo non riserva lo slot e non garantisce continuità radio.

ELM con reset, eco disattivato, header visibili e protocollo 6, CAN 11 bit a 500 kbit/s da confermare. Si richiede un'identificazione ATI ELM327 o STN e conferma di ATSH e ATCRA. Filtro RX anche in software. Lista chiusa di letture 01 e 22. Nessuna scansione di DID, sessione diagnostica estesa, accesso di sicurezza, scrittura ECU, cancellazione guasti, mantenimento in vita o VIN. Il trasporto ISO-TP gestisce il controllo di flusso. La prova opzionale estesa aggiunge soltanto letture.

Il primo `NO DATA` sulla sonda iniziale interrompe la prova. In seguito si salta il resto della centralina silenziosa e ci si ferma dopo due silenzi consecutivi. Un silenzio può indicare un identificatore assente o un'auto a riposo. Non forzare nuovi tentativi. I rifiuti 11, 12 e 31 vengono registrati e si passa alla lettura seguente. Gli altri NRC, incluso 78 senza positivo nello stesso scambio, fermano la prova. Timeout, frame indecifrabile, errore di bus o disconnessione interrompono il ciclo. Lunghezza o plausibilità errate scartano il singolo valore.

## Fonti e protocollo

Indirizzi TX → RX dalla tabella [Twingo di ZoeWeb](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2/_Ecus.csv). I campi From e To del CSV sono rispettivamente RX e TX dal punto di vista del tester. Le directory [ZoeWeb](https://github.com/pjpetrov/zoeweb/tree/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2) e [CanZE](https://github.com/fesch/CanZE/tree/e9554a6081187b034ff79d032e2eaeb94c1206b1/app/src/main/assets/Twingo_3_Ph2) hanno gli stessi blob per questa variante. Sono una sola evidenza. Nessuna include file di campi dedicati a LBC o EVC. I file generali non colmano la lacuna.

Formule sui soli byte dati, ordine big-endian. U indica un intero senza segno, S con segno in complemento a due. Le posizioni partono da zero. Le soglie in codice sono controlli di plausibilità scelti per il test. Tutti i segnali sono sperimentali, comprese le letture standard.

| TX → RX | Richiesta | Dato e formula | Evidenza |
|---|---|---|---|
| 743 → 763 | 220207 | Contachilometri U24 km | Twingo, TDB_Fields.csv e caso OBDb 2023 |
| 743 → 763 | 222006 | Tensione quadro U16 / 1000 V | Twingo, TDB_Fields.csv |
| 7E4 → 7EC | 015B | SOC OBD U8 × 100 / 255 % | OBDb 2023 e J1979, confronto col quadro necessario |
| 7E4 → 7EC | 019A | 6 byte, bit 1 del primo abilita U16 a 2 / 64 V, bit 2 abilita S16 a 4 / 10 A | OBDb 2023 e J1979, una sola risposta multiframe |
| 75A → 77E | 2270D7 | Tensione HV vista dal PEB U16 / 2 V | Twingo, PEB_Fields.csv |
| 75A → 77E | 22703C | Totalizzatore EVC U24 km | Twingo, PEB_Fields.csv |
| 75A → 77E | 22700C | Temperatura inverter U24 / 512 − 40 °C | Twingo, PEB_Fields.csv |
| 7E4 → 7EC | 223206, 223451 | SOH U8 %, autonomia U16 km | Solo ipotesi Zoe, EVC_Fields.csv |
| 79B → 7BB | 229002, 229003 | SOC utente e SOH U16 / 100 % | Solo ipotesi Zoe Ph2, LBC_Fields.csv |
| 79B → 7BB | 229012, 229013, 229014 | Temperatura media, minima, massima U16 / 16 − 40 °C | Solo ipotesi Zoe Ph2, LBC_Fields.csv |

Il [caso 2023 OBDb](https://github.com/OBDb/Renault-Twingo/tree/93938c73acdf09b66fc127bc75ea55c837f29224/tests/test_cases/2023) elenca 015B e 019A e fornisce un esempio di contachilometri. Non documenta la corrispondenza esatta con la batteria da 22 kWh. Per la struttura standard si è consultata la [raccolta OBDb SAEJ1979](https://github.com/OBDb/SAEJ1979/blob/1abdef6ae0c1b9134c8f2a10911a9daa1354649d/signalsets/v3/default.json). Entrambi i repository OBDb indicano [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

Le ipotesi aggiuntive provengono da [EVC Zoe](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE/EVC_Fields.csv) e [LBC Zoe Ph2](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv). Quest'ultimo usa indirizzamento a 29 bit sulla Zoe. Per la prova si impiega esclusivamente la coppia a 11 bit riportata nella tabella Twingo. Quei DID potrebbero non esistere o indicare altro. Nessuna sostituzione automatica del SOC OBD, nessuna stima di autonomia da capacità nominale. L'indicatore di carica della batteria di riserva del DCM e la correzione di autonomia carburante del quadro non sono misure di trazione.

Il codice originale e le nuove implementazioni restano sotto la licenza MIT inclusa. ZoeWeb (GPL-3.0) e CanZE (GPL-3.0 o successiva) sono riferimenti tecnici. Sono stati consultati singoli fatti di protocollo. Nessun sorgente, tabella importata, fixture originale o database esterno è distribuito con il componente. Le risposte dei test sono sintetiche.

## Rapporto di sviluppo e riproduzione

Base del fork `dcdb435` con piano `4d2a135`, upstream osservato `f23d18d`. La modifica preliminare gestiva TX/RX nella sessione. Mancavano la propagazione dal profilo, la chiave completa della cache nel coordinatore e i test. Corretti anche il caso del primo frame troncato e il controllo della risposta ai comandi di selezione. I profili esistenti conservano la convenzione TX + 8 e la ripetizione singola su NRC 78. Non sono stati provati su veicoli fisici.

| Ambiente | Esito |
|---|---|
| Base Python 3.13 | 64 test superati. Ruff segnalava E501 nel commit preliminare. |
| Python 3.13, requisiti del progetto | 91 test unitari e 31 del componente superati. Ruff e compilazione superati. Avvisi di deprecazione relativi al banco Bluetooth e a pytest-asyncio. |
| Core 2026.12.2, Python 3.14.10 | Configurazione da interfaccia simulata, servizi HA, caricamento sensori, 14 letture, 17 entità valorizzate, diagnostica e scaricamento. Radio, risposte e sensore JK simulati. Dipendenze host Bluetooth, frontend e HTTP isolate. |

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
../core-twingo/bin/python -m scripts.twingo_smoke
```

Per la convalida confrontare SOC, autonomia e distanza con il quadro nello stesso momento, tensione HV con il PEB e temperature con l'ordine minimo ≤ media ≤ massimo. Per SOH e corrente serve un riferimento indipendente. Una risposta positiva da sola non verifica il significato di un campo. Prima di valutare il polling automatico occorrono evidenze di rilascio dello slot, sonno del veicolo e continuità del JK.
