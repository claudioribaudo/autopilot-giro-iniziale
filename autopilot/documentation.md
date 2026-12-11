# autopilot

## What it does
Implements the MAPE-K loop of the Autopilot demo (Python port of the original Node-RED flow).

- **Monitor.** It receives machine status and finished packages from the simulator.
- **Analyse.** Three analyses run on the incoming data:
  - **Production QC**: good/total ratio over all packages, checked once more than 100 packages are counted.
  - **Batch QC**: good ratio over the last `batch_size` packages.
  - **Block Analysis**: 16 rules on the robot, package loader and pallet loader states (starving, blocked, producing). Each rule says which speeds to raise or lower.
  When quality is below `quality_threshold`, the suggested robot speed comes from the speed-prediction ML service. The autopilot asks it at start-up and every time the threshold changes.
- **Plan.** It keeps the latest result of each analysis and resolves conflicts with the fixed priority Production QC, then Batch QC, then Block Analysis. Only the robot and the package loader can be controlled.
- **Execute.** When automation is on, it sends the new speeds to the simulator. When automation is off, the plan is published as a human-readable suggestion.

A monitoring dashboard is served at `/autopilot/ui`. It shows the line live and has controls for automation, threshold, speeds and reset.

## Input/Output
| Port | Direction | Channel | Notes |
|---|---|---|---|
| portsToExpose (8000) | in | HTTP endpoint | REST API below |
| input-dataset-1 | in | HTTP endpoint | Simulator address: wire the nodered-simulator `output-dataset` here. Used for `POST /robot/speed`, `POST /load/speed`, `POST /reset`, `GET /line` |
| input-dataset-2 | in | HTTP endpoint | ML address: wire the speed-prediction `output-dataset` here. Used for `POST /infer` `{"quality": threshold}`, which returns `{"speed": n}` |
| output-dataset | out | HTTP endpoint | Address of this service: wire it to the nodered-simulator `input-dataset` |

REST API (default port 8000):

| Method | Path | Effect |
|---|---|---|
| POST | /package, /pallet, /robot | Machine status events from the simulator (Block Analysis) |
| POST | /good_area, /scrap_area | Finished package events from the simulator (Production and Batch QC) |
| GET / POST | /threshold | Read or set the quality threshold, `{"threshold": 0-1}` |
| GET / POST | /automate | Read or toggle automatic execution |
| GET | /suggestions | Latest suggestion. Returns 204 when there is nothing new or automation is on |
| POST | /analysis/package/reset | Resets the QC counters and the threshold to their initial values |
| POST | /planner | Feeds one analysis result to the planner |
| POST | /execute | Feeds a plan to the executor |
| GET | /line | Proxy to the simulator line status |
| POST | /robot/speed, /load/speed, /reset | Proxies to the simulator |
| GET | /autopilot/ui | Web dashboard |

## Parameters
| Key | valueType | Default | Mandatory | Effect |
|---|---|---|---|---|
| simulator_url | STRING | | no | Manual simulator URL, for example http://bda-BDA-SERVICE:80. Overrides `input-dataset-1` |
| ml_url | STRING | | no | Manual speed-prediction URL, for example http://bda-BDA-SERVICE:80. Overrides `input-dataset-2` |
| quality_threshold | DOUBLE | 0.85 | no | Target good-package ratio (0-1) |
| batch_size | DOUBLE | 50 | no | Packages per batch quality check |
| automate | BOOLEAN | false | no | Start with automatic execution enabled |

## Wiring in the ALIDA Designer
The three services talk through endpoint ports (the HTTP circles of the Designer). Each service exposes its own `output-dataset`. The service that calls it gets the address on its input:

| From (output) | To (input) | Used for |
|---|---|---|
| autopilot `output-dataset` | nodered-simulator `input-dataset` | the simulator sends machine events to the autopilot |
| nodered-simulator `output-dataset` | autopilot `input-dataset-1` | the autopilot sets speeds on the simulator and reads `/line` |
| speed-prediction `output-dataset` | autopilot `input-dataset-2` | the autopilot calls `/infer` |

The input receives the endpoint asset of the wired output, `{"dataset": {"type": "endpoint", "details": {"url": "http://bda-BDA-SERVICE:80"}}}`. The service reads the in-cluster URL from `dataset.details.url`, so no address has to be typed by hand.

Fallback: if wiring is not possible, leave the ports unwired and set the URL parameter by hand to the in-cluster address `http://bda-BDA-SERVICE:80` shown in the target service page. The URL parameter always wins over the port.

## Example
The dashboard is at the autopilot public URL (its `expose.host`) followed by `/autopilot/ui`, for example `https://alida.devng.alidalab.it/UUID/autopilot/ui`. API examples:
```
curl -X POST https://alida.devng.alidalab.it/UUID/threshold -H "Content-Type: application/json" -d '{"threshold": 0.9}'
curl -X POST https://alida.devng.alidalab.it/UUID/automate
curl https://alida.devng.alidalab.it/UUID/suggestions
```

## Edge cases
- If an address is missing (port not wired and URL parameter empty), the service stops at start-up with an explicit message.
- If the ML service is not up yet, the autopilot retries every 5 s. Until then the suggested robot speed is empty.
- Messages to the planner and to the executor are throttled to 1 per second, and extra messages are dropped, like the delay nodes of the original flow. The planner throttle is kept separately for each analysis.
- The same plan is never executed twice in a row.
- The `ml_dataframe.csv` dataset collection of the original flow was not connected and is not included.
- State is kept in memory.
