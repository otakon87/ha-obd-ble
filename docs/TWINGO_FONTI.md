# Twingo III Electric 22 kWh · perché provare due profili Zoe

**14 dicembre 2026 · Esperimento 0.3.1a3**

La prima domanda è se il controller batteria (LBC) risponde a una richiesta di tensione di cella sulla coppia di indirizzi della Zoe Ph2. La seconda è se il caricatore di bordo (BCB) misura la potenza attiva di rete. Sono prove indipendenti, selezionabili una alla volta nella [guida operativa](TWINGO_TEST.md).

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

## Ricarica · charging11

Sette riferimenti a 11 bit comprendono anche tensione e corrente EVC. La [scheda BCB specifica Twingo](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/Twingo_3_Ph2/BCB-OBC_Fields.csv#L104-L173) è disponibile direttamente e documenta altre quattro letture a 792 → 793.

| Richiesta | Campo diagnostico | Ipotesi |
|---|---|---|
| 22504A | mains_w | U16 − 20000 W, potenza attiva assorbita dalla rete |
| 225017 | mains_type | Tre bit bassi, 1 per AC monofase, 2 per AC trifase |
| 225026 | pilot_pct | Primo byte / 2 %, duty cycle del segnale pilota |
| 222001 | phase1_a | U16 / 16 − 200 A, corrente efficace della prima fase |

La stessa richiesta 222001 all'EVC ha un altro significato. La riproduzione controlla anche TX e RX. La [potenza DC in CanZE](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/actors/Fields.java#L285-L307) deriva da tensione e corrente. La prova conserva il prodotto in watt con il suo segno. Verificare il verso della corrente sulla Twingo. La misura AC include perdite e utenze. Il duty cycle indica una condizione del segnale pilota. Nessuna di queste misure da sola certifica la potenza massima della colonnina. Il limite accettabile dalla batteria è un'altra grandezza, candidata 229018 per LBC Ph2.

## Storico e verifiche ancora aperte

La [schermata CanZE](https://github.com/fesch/CanZE/blob/2b750d60c1f494d9ec7144f4fdd03afa6e1f8418/app/src/main/java/lu/fisch/canze/activities/ChargingHistActivity.java#L48-L71) distingue le sessioni storiche dai contatori cumulativi. Sono candidati futuri i gruppi EVC 2233D4–2233D9 e i [contatori LBC Ph2](https://github.com/pjpetrov/zoeweb/blob/eb8bc28af89d30a285ec74c530c96730182431e7/assets/ZOE_Ph2/LBC_Fields.csv#L881-L916) 229210 e 229215 per le cariche complete e parziali, 229243 e 229247 per le energie caricate e recuperate. La 0.3.1a3 non interroga lo storico.

Segnalazioni ancora da verificare direttamente per indisponibilità dei contenuti durante la ricerca (HTTP 403) — [ForumElettrico, bilanci](https://www.forumelettrico.it/forum/twingo-ze-tempo-di-bilanci-t45229.html), [rilevazioni sperimentali](https://www.forumelettrico.it/forum/twingo-rilevazioni-sperimentali-t19525.html) e [video](https://m.youtube.com/watch?v=d1cPKsRAFyI&pp=2AEAkAIB). Servono soprattutto versione dell'app, profilo mostrato, stato dell'auto, unità e misure contemporanee. Una schermata aiuta a interpretare il valore. La verifica del protocollo richiede una risposta CAN con identificativo.

I dati tecnici sono stati interpretati singolarmente. Le fonti CanZE e ZoeWeb sono GPL, l'implementazione Python è originale MIT. Nessun database, log privato o immagine di terzi è incluso.
