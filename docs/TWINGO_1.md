# Renault Twingo III Electric 22 kWh · 1.0.2 locale

Questa versione riunisce letture manuali, monitoraggio della ricarica e richiesta di pausa alla soglia. Il profilo usa Veepeak BLE oppure Vgate iCar Pro 2S. La funzione automatica è disattivata al primo avvio. Il nuovo percorso di pausa è stato provato in simulazione. La verifica con la wallbox reale resta da fare.

## Correzione 1.0.2 · Diagnostica per strato e veicolo a riposo

- **`obd_ble.twingo_read`** ora sintetizza lo stato di ogni livello (`BLE · ELM327 · ECU`, es. `BLE OK (0.32s) · ELM OK (ELM327 V2.3, 12.8V) · EVC/LBC NO DATA`). Quando BLE ed ELM327 sono pronti (`adapter.status == "ready"`), la disconnessione è confermata (`disconnect == "ok"`), il protocollo non è rimasto incerto e le centraline restituiscono `no_data_stop`, l'azione **non** solleva più `ServiceValidationError` ma restituisce un risultato strutturato opzionale `vehicle_asleep` (`SupportsResponse.OPTIONAL`), lasciando invariati i dati precedenti e registrando il riepilogo in log a livello `INFO`.
- **Cooldown a veicolo a riposo:** in questo scenario pulito (`clean_asleep`) il contatore `consecutive_failures` resta a `0` evitando il backoff esponenziale (`240/480/960 s`), pur mantenendo la pausa minima di **120 s** a protezione dello slot BLE del proxy.
- **Sensore Gestione ricarica:** `esito_lettura` segnala `Veicolo a riposo (nessuna risposta da EVC e LBC)` per `no_data_stop` ed è stato aggiunto l'attributo `diagnostica_lettura`.
- **Trasporto BLE (`elm/transport.py`):** il percorso `guarded` utilizza `bleak_retry_connector.establish_connection(..., max_attempts=1)` eliminando il warning `habluetooth.wrappers` pur preservando il singolo tentativo.

## Correzione 1.0.1 · Lettura parziale

Per passare dalla 1.0.0 bastano il backup, la sostituzione della cartella e il riavvio di Core descritti ai punti 1 e 2. Conservare la dashboard, lo script manuale e le automazioni già presenti. Non occorre attivare il controllo automatico. Il pulsante della vista Gestione Auto continua a chiamare `obd_ble.twingo_read`.

La lettura manuale `battery29` cerca prima EVC e LBC, iniziando dal SOC di ciascuna. Interroga il quadro strumenti (TDB) e il PEB soltanto dopo le centraline principali. Il silenzio del quadro non impedisce più di leggere la batteria. Le misure valide vengono aggiornate singolarmente. Le altre mantengono il valore e la data di acquisizione precedenti. Nel popup Diagnostica OBD confrontare le date, in particolare quella del chilometraggio.

In Strumenti → Stati aprire Gestione ricarica. Dopo un tentativo OBD `battery29` gli attributi `esito_lettura`, `ultimo_tentativo`, `misure_valide` e `centraline_senza_dati` descrivono l'ultima prova in memoria. La sola tensione letta dall'adattatore non vale come risposta del veicolo. Se le due prime richieste SOC ricevono entrambe `NO DATA`, l'azione termina con un messaggio esplicito, senza altre interrogazioni. Il silenzio non dimostra lo standby.

Conservare il limite di attesa indicato da HA tra le prove, almeno 120 secondi dopo una connessione. I risultati parziali manuali non autorizzano pause della wallbox. Il percorso AC continua a richiedere campioni completi e coerenti.

## Aggiornamento

1. A ricarica conclusa e con prove ferme, salvare un backup completo di HA, la cartella precedente fuori da `custom_components`, le automazioni e l'eventuale registro di laboratorio.
2. Estrarre il pacchetto. Sostituire per intero **solo** `/config/custom_components/obd_ble` con `custom_components/obd_ble` dello ZIP. Controllare che `manifest.json` riporti `1.0.1`. Riavviare Core. Mantenere la voce Twingo esistente e la configurazione ESPHome.
3. In **Impostazioni → Dispositivi e servizi → OBD BLE Vehicle Monitor → Configura → Sensori e diagnostica** controllare il tempo di funzionamento JK BMS e la potenza istantanea della presa dedicata, in W o kW. Modificare questi due riferimenti riporta la gestione in manuale.
4. Controllare la presenza del sensore Gestione ricarica, normalmente `sensor.twingo_gestione_ricarica`. Verificare che gli ID coincidano con quelli delle automazioni. Se un sensore principale era disabilitato, riabilitarlo dal dispositivo. I nomi storici possono conservare diciture di verifica. Gli identificativi univoci delle letture non cambiano.
5. Installare la dashboard e aggiornare le automazioni esterne prima di attivare la gestione. Il pacchetto personale HA contiene la procedura e i file adattati alla Prism. Su altri impianti adattare entità, stati e notifiche. Nessun comando di ricarica viene inviato tramite OBD.
6. In **Configura → Gestione ricarica** impostare stato della presa, errore, modalità, obiettivo, SOC Renault e SOC Renault validato. Usare sensori distinti. Selezionare la modalità. Dopo il riavvio HA attende una nuova finestra di ricarica stabile prima di interrogare il veicolo.

## Modalità operative

| Modalità | Letture automatiche | Richiesta di pausa |
|---|---|---|
| Manuale | Nessuna | Nessuna dal componente |
| Monitoraggio | Soltanto durante erogazione AC normale | Nessuna dal componente. Si può osservare la soglia |
| Automatica | Come in monitoraggio | Per obiettivi da 40 a 95%, passo 5. Con 100% conclude la vettura |

Le automazioni della casa possono avere effetti indipendenti. Nella configurazione personale preparata, in manuale e monitoraggio resta attiva la logica precedente di arresto sul SOC Renault validato. Per usare la LBC come riferimento di arresto selezionare **Automatica** dopo la migrazione. Non lasciare in parallelo la precedente automazione di fine carica.

### Come viene scelto il SOC

- Il dato primario è il SOC utente LBC, richiesta `229002` a 29 bit, risoluzione 0,01 punti. Niente compensazione per cruscotto o cloud. Il SOC EVC `222002` deve provenire dalla stessa lettura e differire al massimo di 2 punti. Il SOH resta una stima della centralina.
- Serve una lettura AC completa con rete presente, potenza e corrente positive, protocollo ripristinato, disconnessione e slot libero, aggiornamento JK durante la prova e campioni temporanei entro 120 secondi. Il confronto avviene alla ricezione. Una misura precedente resta visibile con il suo orario, senza autorizzare comandi fra le letture.
- Se la lettura locale fallisce, inclusi adattatore assente o proxy occupato, viene valutato il SOC Renault Cloud. Deve essere numerico, tra 0 e 100, uguale al SOC validato e riportato in HA durante la sessione da non più di 420 secondi. Se era invariato dall'avvio della sessione si attendono due segnalazioni distinte distanti almeno un minuto. L'orario di ricezione HA non certifica l'orario di misura sul veicolo. Nessun aggiornamento forzato del cloud.
- Se i due SOC locali sono discordanti la decisione per SOC rimane sospesa fino a un nuovo campione locale valido o alla fine della sessione. In assenza di dati validi la scelta predefinita è **Solo avviso**. L'opzione **Richiedi pausa** richiede la pausa precauzionale dopo 15 minuti di indisponibilità continua rilevata, solo in automatica e sotto il 100%. Con il solo avviso la carica può superare il limite.
- La stima temporale usa due campioni locali consecutivi in crescita e presuppone ritmo costante. Rallentamento finale, perdite e bilanciamento possono modificarla. Una soglia è rilevata al campionamento successivo, quindi il valore di arresto può superarla.

### Stato e priorità

Il componente osserva gli stati già presenti in HA ogni 5 secondi. Parte dopo almeno 60 secondi con stato `charging`, modalità `normal`, errore `none`, obiettivo valido e potenza positiva fino a 25 kW riportata entro 20 secondi. Il JK deve riportare un numero entro 20 secondi e il proxy deve indicare uno slot libero. Nessuna lettura BLE periodica durante l'inattività. La sola connessione del cavo non abilita la lettura automatica.

L'intervallo normale è 300 secondi, configurabile fra 150 e 600. Negli ultimi 5 punti scende a 150 secondi. A 100% LBC con obiettivo 100% cessano le letture della sessione. Dopo errori i tentativi automatici sono distanziati di 240, 480 e fino a 960 secondi. La verifica del JK e dello slot prosegue senza OBD per due minuti. Un controllo successivo irregolare arresta i nuovi tentativi automatici della sessione. I controlli riducono la contesa sul proxy ma non possono riservare fisicamente uno slot.

Il sensore Gestione ricarica espone `mode`, `source`, `soc`, `target`, `sample_at`, `eta_min`, `problem` e diagnostica. La sorgente può essere `lbc`, `renault_cloud` o `protezione`. Per una soglia parziale serve un'automazione esterna che reagisca a `richiesta_pausa`, ricontrolli obiettivo, fonte e wallbox e comandi una sola pausa. Il componente cerca `paused` e una nuova potenza di 0 W entro 30 secondi. In assenza di conferma segnala l'errore, senza ripetere il comando. Gli avvisi usano l'evento `obd_ble_twingo_alert`. Nessun riavvio automatico della Prism.

Con obiettivo 100% la Twingo conclude l'assorbimento. L'automazione personale verifica attesa a 0 W per 60 secondi, modalità normale, nessun errore e nessuna pausa richiesta. Indica fine erogazione. Non dimostra il bilanciamento completo né una specifica corrente di standby.

## Letture su richiesta e ripristino

**Configura → Leggi batteria** oppure `obd_ble.twingo_read` con il solo `config_entry_id` avviano una lettura amministrativa `battery29`. Quadro, accensione, posizione P e freno non sono richiesti. La lettura può risvegliare il veicolo. Se le centraline dormono può fallire. Usare il comando consapevolmente, evitando distrazioni alla guida. Evitare letture manuali nel corso della gestione automatica. Per una lettura AC con controllo wallbox serve erogazione effettiva.

Per la [diagnostica avanzata](TWINGO_TEST.md), il [collaudo passivo](TWINGO_COLLAUDO.md) o la prova singola di un ciclo selezionare Manuale. Non sono previste scritture ECU, attuazioni, accessi di sicurezza o cancellazioni DTC. Lo standby del Vgate e l'idoneità permanente restano da accertare. Senza misura diretta non si può certificare l'assorbimento o confermare i 3 mA nominali.

Per tornare alla versione precedente scegliere Manuale fuori ricarica, verificare la disconnessione, ripristinare le automazioni precedenti e la cartella salvata, quindi riavviare Core. Conservare il backup completo per ripristinare anche le opzioni.
