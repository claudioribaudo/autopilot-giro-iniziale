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
| simulator_url | out | HTTP endpoint | `POST /robot/speed`, `POST /load/speed`, `POST /reset`, `GET /line` |
| ml_url | out | HTTP endpoint | `POST /infer` `{"quality": threshold}` returns `{"speed": n}` |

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
| simulator_url | STRING | | yes | Base URL of the simulator: its `expose.host` in the workflow export, for example https://alida.devng.alidalab.it/UUID |
| ml_url | STRING | | yes | Base URL of speed-prediction: its `expose.host` in the workflow export, for example https://alida.devng.alidalab.it/UUID |
| quality_threshold | DOUBLE | 0.85 | no | Target good-package ratio (0-1) |
| batch_size | DOUBLE | 50 | no | Packages per batch quality check |
| automate | BOOLEAN | false | no | Start with automatic execution enabled |

## Example
Put the three services in the same workflow **without any edge between them**. An edge creates a dependency, and in a BATCH workflow the target would wait forever for these servers to finish. Save the workflow, open its export and copy the simulator and speed-prediction `expose.host` values into `simulator_url` and `ml_url` (manually or with Global variables). The dashboard is at the autopilot `expose.host` followed by `/autopilot/ui`, for example `https://alida.devng.alidalab.it/UUID/autopilot/ui`. API examples:
```
curl -X POST https://alida.devng.alidalab.it/UUID/threshold -H "Content-Type: application/json" -d '{"threshold": 0.9}'
curl -X POST https://alida.devng.alidalab.it/UUID/automate
curl https://alida.devng.alidalab.it/UUID/suggestions
```

## Edge cases
- If the ML service is not up yet, the autopilot retries every 5 s. Until then the suggested robot speed is empty.
- Messages to the planner and to the executor are throttled to 1 per second, and extra messages are dropped, like the delay nodes of the original flow. The planner throttle is kept separately for each analysis.
- The same plan is never executed twice in a row.
- The `ml_dataframe.csv` dataset collection of the original flow was not connected and is not included.
- State is kept in memory.
