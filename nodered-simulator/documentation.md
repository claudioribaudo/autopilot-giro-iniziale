# nodered-simulator

## What it does
Simulates the packaging line of the Autopilot demo (Python port of the original Node-RED flow):

1. **Package loader** creates an empty package every 60/load_speed seconds.
2. **Pallet loader** creates a pallet every 60/pallet_speed seconds.
3. **Robot** takes one package and one pallet every 60/robot_speed seconds. Its quality goes from 99% at low speed to 90% at high speed (sigmoid centred on speed 10).
4. **Camera**, **Smartwatch** and **Labeler** inspect one package every 5 s each. A package passes each check with probability equal to the robot quality.
5. Packages end in the **Good area** or the **Scrap area**.

Every queue holds at most `max_queue_size` items. When a queue is full the upstream machine becomes `blocked`. A watchdog (every 3 s) unlocks the loaders and the robot as soon as their queue has room again. The robot is `starving` when it has no package or no pallet. Energy consumption grows exponentially with speed.

At every cycle the simulator sends the machine status and each finished package to the autopilot over HTTP:

| Call | When |
|---|---|
| `POST {autopilot_url}/package` | every package loader cycle |
| `POST {autopilot_url}/pallet` | every pallet loader cycle |
| `POST {autopilot_url}/robot` | every robot cycle |
| `POST {autopilot_url}/good_area` | package passed all checks |
| `POST {autopilot_url}/scrap_area` | package failed a check |

Every `pallet_speed_cycle_seconds` the pallet loader speed is set to a random value between 1 and 20. This is the disturbance of the original demo, which the autopilot has to compensate.

## Input/Output
| Port | Direction | Channel | Notes |
|---|---|---|---|
| portsToExpose (8000) | in | HTTP endpoint | REST API below |
| input-dataset | in | HTTP endpoint | Autopilot address: wire the autopilot `output-dataset` here |
| output-dataset | out | HTTP endpoint | Address of this service: wire it to the autopilot `input-dataset-1` |

REST API (default port 8000):

| Method | Path | Body | Effect |
|---|---|---|---|
| GET | /status | | Counters, rates, machine status, queues, config |
| GET | /line | | Last event per station plus conveyor contents (used by the autopilot UI) |
| POST | /config | `{"load_speed":5,"robot_speed":4,...}` | Updates any numeric config field |
| POST | /robot/speed | `{"speed": 1-20}` | Robot speed |
| POST | /robot/speed/low | | Robot speed preset 2 (high quality) |
| POST | /robot/speed/high | | Robot speed preset 18 (low quality) |
| POST | /load/speed | `{"speed": 1-20}` | Package loader speed |
| POST | /pallet/speed | `{"speed": 1-20}` | Pallet loader speed |
| POST | /unlock/{machine} | | Manual unlock: load, robot, camera, watch, label or all |
| POST | /pallets/refill | `{"amount": 5}` | Adds ready pallets |
| POST | /packages/refill | `{"amount": 200}` | Adds ready packages |
| POST | /reset | | Full reset of queues, counters and locks |

## Parameters
| Key | valueType | Default | Mandatory | Effect |
|---|---|---|---|---|
| autopilot_url | STRING | | no | Manual autopilot URL, for example http://bda-BDA-SERVICE:80. Overrides `input-dataset` |
| load_speed | DOUBLE | 5 | no | Initial package loader speed, pieces per minute (1-20) |
| pallet_speed | DOUBLE | 10 | no | Initial pallet loader speed, pieces per minute (1-20) |
| robot_speed | DOUBLE | 4 | no | Initial robot speed, pieces per minute (1-20) |
| max_queue_size | DOUBLE | 20 | no | Capacity of each queue |
| ready_packages | DOUBLE | 500 | no | Empty packages available at start |
| ready_pallets | DOUBLE | 10 | no | Pallets available at start |
| pallet_speed_cycle_seconds | DOUBLE | 300 | no | Period of the random pallet speed disturbance. 0 disables it |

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
From outside the cluster the service answers on its public URL (the `expose.host`, for example `https://alida.devng.alidalab.it/UUID`):
```
curl https://alida.devng.alidalab.it/UUID/status
curl -X POST https://alida.devng.alidalab.it/UUID/robot/speed -H "Content-Type: application/json" -d '{"speed": 8}'
```

## Edge cases
- If neither `input-dataset` nor `autopilot_url` gives an address, the service stops at start-up with an explicit message.
- If the autopilot is unreachable, events are dropped and logged, and the line keeps running.
- Camera and Smartwatch locks are not released by the watchdog, as in the original flow. Use `POST /unlock/camera` or `POST /unlock/watch`.
- Packages scrapped by the camera or the smartwatch carry no `outcome` field, as in the original flow. Only labeler results are `good` or `scrap`.
- Pulsar producers, the StreamPipes integration and the 3D visualizer of the original demo are not included.
- State is kept in memory: a restart starts a fresh line.
