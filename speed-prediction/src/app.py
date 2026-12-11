from typing import Annotated

from fastapi import FastAPI
from pydantic import BaseModel, Field

from utils import SpeedModel, StripAlidaPrefix

model = SpeedModel()

app = FastAPI(
    title="Inference Model",
    description="This service predicts the suggested robot speed based on the given quality",
)
app.add_middleware(StripAlidaPrefix)  # accept https://<alida-host>/<uuid>/... paths


class Request(BaseModel):
    quality: Annotated[float, Field(ge=0, le=1)]


class Response(BaseModel):
    speed: Annotated[int, Field(ge=1, le=20)]


@app.post("/infer", response_model=Response, description="Makes inference given a quality score")
async def infer_data(request: Request):
    speed = model.predict_speed(request.quality)
    print(f"infer quality={request.quality} -> speed={speed}", flush=True)
    return Response(speed=speed)
