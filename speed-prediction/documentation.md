# speed-prediction

## What it does
Given the desired production quality (0-1), returns the robot speed (integer 1-20) expected to achieve it.
It is the ML component of the Autopilot workflow: the autopilot service calls it at start-up and every time
the quality threshold changes, and uses the answer as the suggested robot speed.

The model is the same pre-trained neural network shipped in the original demo image
(MinMaxScaler, Dense 16 relu, Dense 8 relu, Dense 1 linear, inverse MinMaxScaler, clip 1-20, rounding).
Its weights are stored in `src/models/weights.json` and evaluated in pure Python, so the image does not need TensorFlow.
Outputs are identical to the original image for every quality value.

## Input/Output
| Port | Direction | Channel | Notes |
|---|---|---|---|
| portsToExpose (8000) | in | HTTP endpoint | REST API below |
| output-dataset | out | HTTP endpoint | Address of this service: wire it to the autopilot `input-dataset-2` |

API:
- `POST /infer` with body `{"quality": 0.85}` returns `{"speed": 10}`.
- `GET /docs` shows the OpenAPI page.

## Parameters
_No user-visible parameters._ The only property is `portsToExpose` (default port 8000).

## Example
In the Designer wire this service `output-dataset` to the autopilot `input-dataset-2`. The autopilot then receives the in-cluster address of this service, `http://bda-BDA-SERVICE:80`. From outside the cluster the service answers on its public URL (`expose.host`):
```
curl -X POST https://alida.devng.alidalab.it/UUID/infer -H "Content-Type: application/json" -d '{"quality": 0.9}'
{"speed": 6}
```
Reference values: 0.75 gives 17, 0.80 gives 13, 0.85 gives 10, 0.90 gives 6, 0.95 gives 2.

## Edge cases
- `quality` missing, not a number or outside [0, 1] returns HTTP 422.
- The model is static: there is no training endpoint, as in the original service.
