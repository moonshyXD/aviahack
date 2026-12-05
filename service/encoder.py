"""Private CPU encoder shared by the API and its analysis subprocesses."""
from contextlib import asynccontextmanager
from threading import Lock
from typing import Annotated

from fastapi import FastAPI
from pydantic import BaseModel, Field

from corpus_mcp.models import dense_model


class Batch(BaseModel):
    inputs: Annotated[list[Annotated[str, Field(max_length=32_000)]], Field(min_length=1, max_length=4)]


@asynccontextmanager
async def lifespan(app):
    dense_model().encode(["MMEL"])
    yield


app = FastAPI(openapi_url=None, lifespan=lifespan)
inference = Lock()


@app.get("/ready")
def ready():
    return {"model": "bge-m3"}


@app.post("/encode")
def encode(batch: Batch):
    with inference:
        vectors = dense_model().encode(batch.inputs)
    return {"vectors": vectors.tolist()}
