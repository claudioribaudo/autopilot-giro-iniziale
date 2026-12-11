# Autopilot Palermo — ALIDA workflow

Replica su ALIDA della demo `autopilot/demo/autopilot` (repo Engineering-Research-and-Development/autopilot).
Tre servizi HTTP che si chiamano a vicenda:

```
                ┌──────────── POST /robot/speed, /load/speed ───────────┐
                ▼                                                       │
   nodered-simulator  ── POST /package /pallet /robot /good_area /scrap_area ──►  autopilot
                                                                        │
                                                         POST /infer    ▼
                                                                 speed-prediction
```

I servizi si collegano con le **porte endpoint** del Designer (i cerchi HTTP). Ogni servizio espone la
propria porta `output-dataset`; chi lo chiama la riceve su un `input-dataset`. La freccia va dal
server al client, cioè al contrario del percorso dei messaggi:

| Output (server) | Input (client) |
|---|---|
| autopilot `output-dataset` | nodered-simulator `input-dataset` |
| nodered-simulator `output-dataset` | autopilot `input-dataset-1` |
| speed-prediction `output-dataset` | autopilot `input-dataset-2` |

L'input riceve `{"dataset":{"type":"endpoint","details":{"url":"http://bda-BDA-SERVICE:80",...}}}`:
il servizio ne estrae l'indirizzo interno al cluster. Come riserva restano i parametri opzionali
`autopilot_url`, `simulator_url` e `ml_url`, che se valorizzati hanno la precedenza (es.
`http://bda-BDA-SERVICE:80`). ALIDA passa la porta come `--ports.default.number=8000`. L'URL pubblico
(`expose.host`, con prefisso `/UUID`) serve solo al browser: per esempio la dashboard dell'autopilot.

Da verificare al primo run: le frecce endpoint non devono bloccare l'avvio come le dipendenze BATCH, e
il ciclo simulatore ⇄ autopilot deve essere accettato. In caso contrario, collega una sola direzione e
usa il parametro URL manuale per l'altra.

---

# nodered-simulator - Specification

## 1. Purpose
Simula una linea di confezionamento (caricatore pacchi, caricatore pallet, robot pallettizzatore,
telecamera, smartwatch, etichettatrice, area buoni e area scarti) con code, blocchi, starvation,
consumi energetici e qualità dipendente dalla velocità del robot. Ad ogni ciclo invia lo stato delle
macchine e l'esito dei pacchi all'autopilot via HTTP ed espone API REST per cambiare le velocità,
sbloccare le macchine, resettare la linea e leggerne lo stato.

## 2. Category
http-endpoint

## 3. I/O channels
| Port | Direction | Channel | Notes |
|---|---|---|---|
| portsToExpose (8000) | in | HTTP endpoint | `GET /status`, `GET /line`, `POST /config`, `POST /robot/speed`, `POST /robot/speed/low`, `POST /robot/speed/high`, `POST /load/speed`, `POST /pallet/speed`, `POST /unlock/{machine}`, `POST /pallets/refill`, `POST /packages/refill`, `POST /reset` |
| autopilot_url | out | HTTP endpoint | `POST {autopilot_url}/package`, `/pallet`, `/robot`, `/good_area`, `/scrap_area` |

## 4. User parameters
| Key | valueType | Default | Mandatory | Effect |
|---|---|---|---|---|
| autopilot_url | STRING | — | no | `expose.host` dell'autopilot, es. https://alida.devng.alidalab.it/UUID |
| load_speed | DOUBLE | 5 | no | Velocità iniziale caricatore pacchi (pezzi/min, 1-20) |
| pallet_speed | DOUBLE | 10 | no | Velocità iniziale caricatore pallet (pezzi/min, 1-20) |
| robot_speed | DOUBLE | 4 | no | Velocità iniziale robot (pezzi/min, 1-20) |
| max_queue_size | DOUBLE | 20 | no | Capienza massima di ogni coda prima del blocco |
| ready_packages | DOUBLE | 500 | no | Pacchi vuoti disponibili all'avvio |
| ready_pallets | DOUBLE | 10 | no | Pallet disponibili all'avvio |
| pallet_speed_cycle_seconds | DOUBLE | 300 | no | Ogni N secondi imposta una velocità pallet casuale 1-20 (disturbo). 0 = disattivo |

## 5. Edge cases & non-goals
- Producer Pulsar, dashboard StreamPipes e visualizzatore 3D della demo originale non sono replicati.
- Se l'autopilot non risponde, l'evento viene scartato e loggato: la simulazione continua.
- Le code camera/smartwatch bloccate non si sbloccano da sole (come nell'originale): usare `POST /unlock/{machine}`.
- Lo stato è in memoria: un riavvio del container riparte da zero.

---

# autopilot - Specification

## 1. Purpose
Implementa il ciclo MAPE-K della demo: riceve dal simulatore stato macchine ed esiti dei pacchi,
analizza la qualità (per lotto e complessiva, rispetto a una soglia) e i blocchi/starvation della linea
(16 casi), risolve i conflitti tra le analisi con una priorità fissa e, se la modalità automatica è attiva,
cambia le velocità del robot e del caricatore sul simulatore. La velocità robot consigliata per la soglia di
qualità viene chiesta al servizio ML. Espone anche la dashboard web di monitoraggio.

## 2. Category
http-endpoint

## 3. I/O channels
| Port | Direction | Channel | Notes |
|---|---|---|---|
| portsToExpose (8000) | in | HTTP endpoint | Eventi dal simulatore: `POST /package`, `/pallet`, `/robot`, `/good_area`, `/scrap_area`. Controllo: `GET/POST /threshold`, `GET/POST /automate`, `GET /suggestions`, `POST /analysis/package/reset`, `POST /planner`, `POST /execute`. Proxy: `GET /line`, `POST /robot/speed`, `POST /load/speed`, `POST /reset`. UI: `GET /autopilot/ui` |
| simulator_url | out | HTTP endpoint | `POST {simulator_url}/robot/speed`, `/load/speed`, `/reset`, `GET /line` |
| ml_url | out | HTTP endpoint | `POST {ml_url}/infer` con `{"quality": soglia}` → `{"speed": n}` |

## 4. User parameters
| Key | valueType | Default | Mandatory | Effect |
|---|---|---|---|---|
| simulator_url | STRING | — | no | `expose.host` del simulatore, es. https://alida.devng.alidalab.it/UUID |
| ml_url | STRING | — | no | `expose.host` di speed-prediction, es. https://alida.devng.alidalab.it/UUID |
| quality_threshold | DOUBLE | 0.85 | no | Soglia di qualità (0-1) sotto cui chiedere di rallentare il robot |
| batch_size | DOUBLE | 50 | no | Numero di pacchi per l'analisi di qualità a lotti |
| automate | BOOLEAN | false | no | Se true l'autopilot applica da solo le azioni al simulatore |

## 5. Edge cases & non-goals
- Il servizio ML viene interrogato all'avvio (con retry ogni 5 s finché risponde) e ad ogni cambio soglia.
- Throttling 1 messaggio/s (gli eccessi vengono scartati) verso planner ed execute, come i nodi delay dell'originale.
- `GET /suggestions` risponde 204 se non ci sono suggerimenti nuovi o se l'automazione è attiva.
- La raccolta del dataset `ml_dataframe.csv` presente nel flow originale non è collegata (nodi orfani) e non è replicata.
- Stato in memoria.

---

# speed-prediction - Specification

## 1. Purpose
Dato un livello di qualità desiderato (0-1) restituisce la velocità del robot (intero 1-20) con cui
ottenerlo. Usa la stessa rete neurale pre-addestrata dell'immagine originale
`ghcr.io/emiliocimino/autopilotmlservice:v0.1.1` (MinMaxScaler → Dense 16 relu → Dense 8 relu → Dense 1 →
MinMaxScaler inverso → clip 1-20 → arrotondamento), con i pesi esportati in JSON ed eseguita in Python
puro, senza TensorFlow.

## 2. Category
http-endpoint

## 3. I/O channels
| Port | Direction | Channel | Notes |
|---|---|---|---|
| portsToExpose (8000) | in | HTTP endpoint | `POST /infer` `{"quality": 0.85}` → `{"speed": 7}` |

## 4. User parameters
_No user-visible parameters._

## 5. Edge cases & non-goals
- `quality` fuori da [0, 1] o mancante → HTTP 422.
- Nessun ri-addestramento: il modello è statico come nell'originale.
