# Twingo III Electric 22 kWh · perché provare due profili Zoe

**Fonti storiche della 0.3.1a7** · Per gli esiti successivi vedere la [guida RC](TWINGO_RC.md).

La prova fisica con Veepeak e 0.3.1a4 ha ottenuto sette risposte dalla LBC della Twingo sugli indirizzi Zoe Ph2. Si possono quindi confrontare le sorgenti a 11 e 29 bit sulla stessa vettura. Il comportamento del caricatore BCB resta da verificare separatamente durante una ricarica già in corso. Consultare la [guida operativa](TWINGO_TEST.md).

## Cosa sappiamo

- Sulla vettura di prova contachilometri e autonomia hanno coinciso col quadro. Il SOC standard ha dato zero con batteria parzialmente carica. Il byte SOH restituito dall'EVC ammette una percentuale plausibile, ancora da confrontare con una misura indipendente.
- [CanZE #703, ultimo intervento](https://github.com/fesch/CanZE/issues/703#issuecomment-1022164064). Un proprietario riferisce grafici, potenze e storico con Zoe R90/110. Per tensioni, temperature e quattro contatori sotto lo storico usa ZE40/ZE50. Il post descrive schermate ottenute con un Vgate iCar2. Mancano log CAN, valori di riferimento e una prova diretta del SOC. [CanZE #800](https://github.com/fesch/CanZE/issues/800) segnala anche un caso iOS senza dati con altro adattatore. La compatibilità dipende dall'implementazione e dalla configurazione.
- Nel codice dell'epoca [la selezione del modello](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/activities/SettingsActivity.java#L120-L136) e [l'associazione ai dati](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/activities/MainActivity.java#L1079-L1101) spiegano il cambio di schermate. I nomi interni dei campi possono restare quelli del vecchio profilo. Contano l'indirizzo e la richiesta associati al modello selezionato.
- I cataloghi [Twingo](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/assets/Twingo_3_Ph2/_Ecus.csv#L7-L15) e [Zoe precedente](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/assets/ZOE/_Ecus.csv#L3-L5) indicano LBC 79B → 7BB ed EVC 7E4 → 7EC. [Zoe Ph2](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/assets/ZOE_Ph2/_Ecus.csv#L18-L27) indica LBC 18DADBF1 → 18DAF1DB. La larghezza dell'indirizzo dipende dalla centralina. La sola presenza di un gateway a 29 bit sulla Twingo non dimostra l'accessibilità della batteria a 29 bit.
- Il precedente NO DATA di 229002 riguarda solo 79B → 7BB. Il [rilevamento di ZoeWeb](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/js/core/detect.js) suggerisce anche 2103 a 11 bit, per un SOC interno. Resta una pista di riserva. CanZE e ZoeWeb condividono dati, quindi la coincidenza di due file derivati dalla stessa origine vale come una sola evidenza.

## Batteria · battery29

Cinque riferimenti a 11 bit precedono sette letture a 29 bit. I riferimenti sono contachilometri, autonomia, SOH e SOC EVC, tensione PEB. Il passaggio di protocollo segue la gestione degli [indirizzi ELM in CanZE](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/devices/ELM327.java#L555-L586). Nessun accesso al gateway, cambio di sessione ECU o tentativo di sblocco. Un veicolo sul quale servisse una sessione diversa potrebbe rimanere silenzioso.

I seguenti valori sono ipotesi ricavate dai [campi LBC Ph2](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L65-L82), dalla [prima tensione](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L138) e dal [primo sensore di temperatura](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L701). U16 è l'intero senza segno ricavato dai due byte dopo la risposta 62 e il DID, byte più significativo per primo.

| Richiesta | Campo diagnostico | Ipotesi |
|---|---|---|
| 229021 | cell_1_v | U16 / 1024 V |
| 229002 | soc_29 | U16 / 100 %, SOC utente |
| 229003 | soh_29 | U16 / 100 % |
| 229005 | pack_v | U16 / 10 V |
| 229131 | temp_1_c | U16 / 16 − 40 °C |
| 229009 e 229007 | cell_min_v e cell_max_v | U16 / 1024 V, ciascuna |

Se arriva NO DATA alla prima lettura LBC, le restanti sei vengono saltate. Se arriva un rifiuto 7F 22 31, la centralina ha risposto e ha rifiutato il parametro. La prova può quindi proseguire con il successivo. Un errore AT prima del primo DID riguarda la configurazione dell'adattatore. Sono tre esiti diversi.

Confrontare il SOC utente con il quadro ad almeno due livelli di carica. I SOC interno e visualizzato possono differire. Uno scarto fra minimo e massimo espresso in mV è significativo solo per campioni coerenti e a carico stabile. Un singolo scarto non dimostra un difetto o un bilanciamento in corso. Il numero di celle e di sonde della Twingo resta da verificare. Nessuna scansione completa.

## Campionamento delle celle e delle temperature · cells29

La 0.3.1a5 usa solo le [prime sei tensioni](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L138-L143) e le [prime quattro sonde](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L701-L704) di Zoe Ph2 come ipotesi per la Twingo. Gli identificatori sono in una lista chiusa. Nessuna ricerca dell'ultimo identificatore disponibile.

| Richieste | Quantità | Conversione | Riscontro fisico |
|---|---:|---|---|
| 229021–229026 | 6 | U16 / 1024 V | risposte per tutte e sei nella 0.3.1a5 |
| 229131–229134 | 4 | U16 / 16 − 40 °C | risposte per tutte e quattro nella 0.3.1a5 |
| 229009 e 229007 | 2 | U16 / 1024 V | entrambe le risposte osservate |
| 222002 e 229002 | 2 | rispettivamente U16 / 50 e U16 / 100 % | entrambe le risposte osservate |

Lo scarto in millivolt usa gli estremi dichiarati dalla LBC, indipendentemente da quante celle si leggono singolarmente. La 0.3.1a5 non assume la posizione fisica delle sonde o la topologia del pacco. Non applica fattori empirici per far coincidere i due SOC. La prova rapida usa i sette campi di `battery29` e solo due riferimenti EVC, autonomia e SOC.

## Ricarica · charging11

Sette riferimenti a 11 bit comprendono anche tensione e corrente EVC. La [scheda BCB specifica Twingo](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2/BCB-OBC_Fields.csv#L104-L173) è disponibile direttamente e documenta altre quattro letture a 792 → 793.

| Richiesta | Campo diagnostico | Ipotesi |
|---|---|---|
| 22504A | mains_w | U16 − 20000 W, potenza attiva assorbita dalla rete |
| 225017 | mains_type | Tre bit bassi, 1 per AC monofase, 2 per AC trifase |
| 225026 | pilot_pct | Primo byte / 2 %, duty cycle del segnale pilota |
| 222001 | phase1_a | U16 / 16 − 200 A, corrente efficace della prima fase |

La stessa richiesta 222001 all'EVC ha un altro significato. La riproduzione controlla anche TX e RX. La [potenza DC in CanZE](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/actors/Fields.java#L285-L307) deriva da tensione e corrente. La prova conserva il prodotto in watt con il suo segno. Verificare il verso della corrente sulla Twingo. La misura AC include perdite e utenze. Il duty cycle indica una condizione del segnale pilota. Nessuna di queste misure da sola certifica la potenza massima della colonnina. Il limite accettabile dalla batteria è un'altra grandezza, candidata 229018 per LBC Ph2.

## Prima acquisizione combinata · charging29

Il nuovo piano conserva la stessa lista di quattro parametri BCB di `charging11` e aggiunge due richieste in sola lettura alle sorgenti già documentate.

| TX → RX | Richiesta | Decodifica sperimentale | Fonte |
|---|---|---|---|
| 792 → 793 | 22500D | Presenza rete, accettati solo payload di un byte pari a 0 o 1. Valori con bit aggiuntivi restano nel registro. | [Twingo III Ph2, BCB](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2/BCB-OBC_Fields.csv#L118) |
| 18DADBF1 → 18DAF1DB | 22900D | Corrente batteria istantanea LBC, (U32 − 48000) / 40 A, quattro byte big-endian. Intervallo di plausibilità scelto da −500 a +500 A. | [Zoe Ph2, LBC](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L75) |

Con la 0.3.1a7, a quadro spento e con ricarica confermata, viene anticipato il gruppo BCB, seguito da EVC e LBC. Il primo parametro controllato è la potenza attiva di rete. A quadro acceso si conserva la sequenza della 0.3.1a6. L'ordine EVC è 222002, 223203, 223451, 223204, 223206. Le risposte note intervallano le due richieste elettriche ancora da verificare. Seguono le quattro letture BCB della tabella precedente, poi 22500D. La LBC viene interrogata per 229002, 229003, 229005 e infine 22900D. La risposta positiva attesa per la corrente occupa sette byte ISO-TP, compresi servizio e identificatore. L'implementazione non interroga il quadro strumenti o il PEB in questo piano.

Il BCB misura il lato rete e le altre due fonti riportano grandezze lato batteria. Le letture non sono simultanee. La corrente LBC è un'ipotesi ricavata da un altro modello e il verso dei due segnali potrebbe differire. Il confronto esterno richiede la potenza attiva effettiva nella stessa finestra temporale. Non usare il segnale di presenza rete, il segno delle correnti o il valore pilota come unico indicatore dello stato di carica.

## Storico e verifiche ancora aperte

La [schermata CanZE](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/activities/ChargingHistActivity.java#L48-L71) distingue le sessioni storiche dai contatori cumulativi. Sono candidati futuri i gruppi EVC 2233D4–2233D9 e i [contatori LBC Ph2](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L881-L916) 229210 e 229215 per le cariche complete e parziali, 229243 e 229247 per le energie caricate e recuperate. La 0.3.1a7 non interroga lo storico.

## Riscontro sui due PDF di ForumElettrico

- [Tempo di bilanci](https://www.forumelettrico.it/forum/twingo-ze-tempo-di-bilanci-t45229.html), PDF di 5 pagine, pp. 1 e 4. Il primo intervento consiglia Zoe40/Zoe50 per il riepilogo, la risposta del 22 febbraio 2026 cita R90/110 per molte informazioni e il profilo più recente per le statistiche. Le immagini mostrano energia utilizzata, recupero, ricariche complete e parziali. La dicitura “Total battery usage” differisce dal nome del campo 229243 nel database. Prima di attribuirgli un significato occorre confrontare gli incrementi durante una carica e durante un viaggio. Il titolo si riferisce ai bilanci di utilizzo, non documenta la durata del bilanciamento delle celle.
- [Rilevazioni sperimentali](https://www.forumelettrico.it/forum/twingo-rilevazioni-sperimentali-t19525.html), PDF di 11 pagine, prima delle tre pagine web. A pp. 2–4 si cita R90/110 e si vede una ricarica con 1972 W di rete, 359,5 V e 4,0 A lato batteria. Il prodotto dà circa 1,44 kW, coerente con gli 1,4 kW visualizzati. Il campo SOC reale è vuoto e le temperature di modulo non sono disponibili nella schermata. A pp. 8–9 il quadro al 100% corrisponde a un SOC utilizzabile del 98,5% e a 0,3 kWh ancora mancanti. A inizio prova i valori sono 52% e 51,9%. Questi dati di un'altra vettura motivano il confronto fra fonti distinte senza correzioni automatiche. Non dimostrano un offset costante, né un indirizzo CAN.
- Il [video segnalato](https://m.youtube.com/watch?v=d1cPKsRAFyI&pp=2AEAkAIB) rimane fuori dalle evidenze perché non disponibile per l'analisi. Per gli adattatori vedere [fonti BLE e procedura](TWINGO_ADATTATORI.md).

I dati tecnici sono stati interpretati singolarmente. Le fonti CanZE e ZoeWeb sono GPL, l'implementazione Python è originale MIT. Nessun database, log privato o immagine di terzi è incluso.
