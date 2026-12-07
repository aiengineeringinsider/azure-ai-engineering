"""Lab 7: a streaming, structured-output FastAPI endpoint with keyless auth.

POST /triage          -> one validated Ticket (structured outputs, non-streaming)
POST /triage/stream   -> Server-Sent Events: `delta` events with partial JSON while the model
                         writes, then one `ticket` event with the validated object, or `error`.
Auth to Azure OpenAI: managed identity / developer login via DefaultAzureCredential.
"""
import json
import logging
import time
from collections.abc import AsyncIterator

import openai
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ch07_foundry.responses_tour import Ticket
from ch07_foundry.safety import classify_openai_error, output_was_filtered
from common.clients import async_openai_client
from common.settings import Settings, get_settings

log = logging.getLogger("lab7")
app = FastAPI(title="Lab 7: streaming structured triage")

INSTRUCTIONS = ("Triage the support message for an Azure platform team. Never include personal data "
                "in the summary. Set needs_human for sev1 or when unsure.")


class TriageRequest(BaseModel):
    message: str = Field(min_length=5, max_length=4000)


def sse(event: str, data: dict | str) -> bytes:
    payload = data if isinstance(data, str) else json.dumps(data)
    lines = "".join(f"data: {line}\n" for line in payload.splitlines() or [""])
    return f"event: {event}\n{lines}\n".encode()


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.post("/triage", response_model=Ticket)
async def triage(req: TriageRequest, s: Settings = Depends(get_settings),
                 client=Depends(async_openai_client)) -> Ticket:
    try:
        resp = await client.responses.parse(model=s.chat_deployment, instructions=INSTRUCTIONS,
                                            input=req.message, text_format=Ticket, max_output_tokens=400)
    except openai.APIStatusError as exc:
        o = classify_openai_error(exc)
        raise HTTPException(o.status, o.code) from exc
    if output_was_filtered(resp) or resp.output_parsed is None:
        raise HTTPException(422, "output_blocked_by_policy")
    return resp.output_parsed


async def triage_events(message: str, s: Settings, client) -> AsyncIterator[bytes]:
    t0 = time.perf_counter()
    first_token_ms = None
    try:
        async with client.responses.stream(model=s.chat_deployment, instructions=INSTRUCTIONS,
                                           input=message, text_format=Ticket,
                                           max_output_tokens=400) as stream:
            async for event in stream:
                if event.type == "response.output_text.delta":
                    if first_token_ms is None:
                        first_token_ms = int((time.perf_counter() - t0) * 1000)
                    yield sse("delta", {"text": event.delta})
            final = await stream.get_final_response()
        if output_was_filtered(final) or final.output_parsed is None:
            yield sse("error", {"code": "output_blocked_by_policy", "retryable": False})
            return
        yield sse("ticket", {"ticket": final.output_parsed.model_dump(),
                             "usage": {"input": final.usage.input_tokens, "output": final.usage.output_tokens},
                             "ttft_ms": first_token_ms,
                             "total_ms": int((time.perf_counter() - t0) * 1000)})
    except openai.APIStatusError as exc:           # headers are already sent: report in-band
        o = classify_openai_error(exc)
        log.warning("model call failed: %s", o.code)
        yield sse("error", {"code": o.code, "retryable": o.retryable})


@app.post("/triage/stream")
async def triage_stream(req: TriageRequest, s: Settings = Depends(get_settings),
                        client=Depends(async_openai_client)) -> StreamingResponse:
    return StreamingResponse(
        triage_events(req.message, s, client), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # disable proxy buffering
