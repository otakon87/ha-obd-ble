# OBD BLE · guida per Gemini

Questo repository contiene un’integrazione Home Assistant e un ramo sperimentale per la Renault Twingo Electric. Leggi [AGENTS.md](AGENTS.md), il [README](README.md) e il manifest nella copia aperta. Se non hai i file, indica i limiti e chiedi soltanto il ramo, la versione e le parti del codice indispensabili, prive di identificatori.

## Scegli il ramo prima di rispondere

| Ramo verificato il 22 dicembre 2026 | Contenuto |
| --- | --- |
| `main` · 0.3.0 | Base del fork, profili Chevrolet Bolt e Kia EV6 |
| [feature/renault-twingo-electric](https://github.com/otakon87/ha-obd-ble/tree/feature/renault-twingo-electric) · 0.3.1a7 | Profilo Twingo sperimentale, adattatori, diagnostica e prove manuali |

Per Twingo leggi [guida alle prove](https://github.com/otakon87/ha-obd-ble/blob/feature/renault-twingo-electric/docs/TWINGO_TEST.md), [adattatori](https://github.com/otakon87/ha-obd-ble/blob/feature/renault-twingo-electric/docs/TWINGO_ADATTATORI.md) e [fonti delle misure](https://github.com/otakon87/ha-obd-ble/blob/feature/renault-twingo-electric/docs/TWINGO_FONTI.md). La guida 0.3.1a7 descrive quella revisione. Se l’installazione dichiara una versione successiva, ad esempio 0.4.0rc1, verifica i file effettivi prima di consigliare un aggiornamento o un ripristino.

## Limiti da mantenere

- Verificare manifest, profili registrati, schema delle azioni e sorgenti prima di attribuire una funzione alla versione esaminata. Non trasferire al profilo Twingo le regole di polling automatico degli altri veicoli.
- Usare test offline e dati sintetici. Nessuna comunicazione con veicolo o adattatore, riattivazione, modifica firmware o pubblicazione di release durante una verifica documentale.
- Separare valori osservati, decodifiche sperimentali e prove simulate. La scomparsa di annunci BLE da sola non dimostra lo standby elettrico.
- Rispondere nella lingua dell’utente. Riportare versione, fonti, test, limiti e procedura di ritorno. Il repository è pubblico. Non inserire VIN, MAC, nomi di dispositivi reali, configurazioni domestiche o trascrizioni personali.
