Ciao. Ho caricato su ALIDA tre servizi che hai già validato come conformi allo standard:

- bda-44821-nodered-simulator
- bda-44821-autopilot
- bda-44821-speed-prediction

## 1. Prima leggi
Leggi il README / documentation.md di tutti e tre i servizi (e se ti serve arguments.py, app.py e meta-model.json) per capire cosa fa ognuno e quali endpoint espone. Poi rispondi alle richieste del punto 4.

## 2. Cosa devono fare insieme
I tre servizi sono la replica della demo "Autopilot" (Engineering, MAPE-K su una linea di confezionamento). Sono tre server HTTP (FastAPI, porta 8000, sempre accesi, non terminano mai) che si chiamano a vicenda in un ciclo:

| Chi chiama | Chi riceve | Chiamate | Quando |
|---|---|---|---|
| nodered-simulator | autopilot | POST /package, /pallet, /robot, /good_area, /scrap_area (JSON) | a ogni ciclo delle macchine, ogni pochi secondi |
| autopilot | speed-prediction | POST /infer {"quality": 0.85} -> {"speed": 10} | all'avvio (riprova ogni 5 s finché risponde) e a ogni cambio di soglia |
| autopilot | nodered-simulator | POST /robot/speed, POST /load/speed {"speed": n}; GET /line; POST /reset | quando l'automazione è attiva e quando si usa la dashboard |

Quindi c'è un ciclo: simulatore -> autopilot -> simulatore, più autopilot -> ML.
La dashboard web è servita dall'autopilot su /autopilot/ui.

In locale, con docker compose, il ciclo funziona: il simulatore manda gli eventi, l'autopilot ottiene la velocità dall'ML e, con l'automazione accesa, cambia da solo la velocità del robot sul simulatore.

## 3. Come li abbiamo collegati finora (e cosa non sappiamo)
- Ogni servizio che ne chiama un altro ha un parametro STRING obbligatorio con l'URL base del destinatario: `autopilot_url` nel simulatore, `simulator_url` e `ml_url` nell'autopilot. Il codice aggiunge il percorso (es. `{ml_url}/infer`).
- Per quanto sappiamo, ALIDA non inietta l'URL di un servizio collegato, quindi questi parametri vanno riempiti a mano o con Global variables.
- I tre servizi vanno messi nel workflow SENZA frecce tra loro. Ogni freccia diventa una `dependency`, e in un workflow BATCH il servizio di destinazione partirebbe solo quando l'origine termina. Questi server non terminano mai, e lo schema contiene un ciclo.
- Leggono la porta da `--ports.default.number` (fallback 8000).
- Rispondono sia su `/percorso` sia su `/UUID/percorso`, grazie a un middleware che toglie il prefisso che ALIDA aggiunge all'URL pubblico.
- Come valore degli URL pensavamo di usare l'`expose.host` di ciascun servizio, letto dall'export del workflow dopo il salvataggio (es. https://alida.devng.alidalab.it/UUID).

Punti che NON abbiamo potuto verificare e su cui ci serve la tua conoscenza della piattaforma:
a. Un container dentro il cluster può chiamare l'URL pubblico (ingress) di un altro servizio dello stesso workflow? Quell'ingress richiede autenticazione?
b. Esiste un hostname interno al cluster (Service Kubernetes) per un servizio esposto, stabile e prevedibile? Con quale schema di nome e porta?
c. L'UUID in `expose.host` è stabile tra un run e l'altro della stessa versione del workflow, o cambia a ogni salvataggio o run?
d. Le porte di input HTTP del Designer (input con `"http": true` ed `"extra": {"format": "endpoint"}`): se colleghiamo la porta esposta di un servizio a una di queste, ALIDA inietta l'URL nel servizio che chiama? Con quale nome di argomento e in che formato? Quel collegamento crea una `dependency` che blocca l'avvio?
e. Per tre servizi sempre accesi conviene un workflow BATCH senza frecce, o esiste un'altra modalità (streaming, serving) più adatta?

## 4. Cosa ti chiedo
1. Rispondi ai punti a-e del paragrafo 3.
2. Proponi il modo corretto e supportato da ALIDA per far comunicare questi tre servizi dentro un unico workflow, replicando il ciclo del paragrafo 2. Il collegamento descritto nel paragrafo 3 è solo la nostra soluzione attuale: se la piattaforma offre un meccanismo migliore, proponilo.
3. Per ciascun servizio, elenca le modifiche necessarie (arguments.py, meta-model.json, codice, documentation.md), con il codice esatto da sostituire. Vincoli:
   - NON cambiare la logica di business. Restano identici: simulazione della linea, analisi qualità e blocchi, risoluzione dei conflitti, decisioni di esecuzione e modello ML. Il comportamento dell'applicativo deve restare lo stesso;
   - PUOI invece cambiare come i servizi comunicano, se lo ritieni più adatto alla piattaforma: endpoint, percorsi, formato dei messaggi, modo di passare gli URL, uso delle porte HTTP del Designer. Se lo fai, adegua tutti i servizi coinvolti, così chiamante e destinatario restano coerenti, e indica chiaramente cosa hai cambiato e perché;
   - rispetta lo standard ALIDA già validato: parse_known_args, defaultValue solo stringa o null, nessuna risorsa nel meta-model, url immagine `docker://dockerhub.alidalab.it/alida/restricted/services/NOME:vVERSIONE`;
   - nessun carattere "minore di" in meta-model.json né in documentation.md, perché il controllo anti-XSS blocca la CI/CD.
4. Spiega passo passo come configurare il workflow nel Designer:
   - quali nodi;
   - quali collegamenti, oppure nessuno;
   - quali parametri e con quali valori;
   - come ottenere quei valori.
5. Dai una procedura di verifica del primo run. I messaggi qui sotto valgono per gli endpoint attuali: se li cambi, aggiornali di conseguenza.
   - **autopilot:** `ML suggested speed for quality 0.85: 10` all'avvio, `POST /robot`, `POST /package` e `POST /pallet` in arrivo dal simulatore, e `AUTOPILOT robot ... -> speed N` dopo `POST /automate`.
   - **simulatore:** nessun messaggio `autopilot POST ... failed`.
   - **speed-prediction:** `infer quality=... -> speed=...`.
   - **dashboard:** risulta LIVE all'URL pubblico dell'autopilot seguito da /autopilot/ui.

   Indica anche cosa fare se compaiono `ML request ... failed` o `autopilot POST ... failed`.

Se per rispondere ti manca un'informazione, dimmelo invece di assumerla.

## 5. Importante: non modificare nulla per ora
In questa prima risposta limitati ad analizzare e proporre:
- rispondi ai punti a-e;
- descrivi la soluzione che consigli;
- elenca le modifiche previste per ogni servizio e la configurazione del workflow.

Non toccare codice, meta-model, servizi o workflow finché non ti confermo la proposta.
