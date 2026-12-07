"""Section 7.4: the Responses API on Azure OpenAI (v1 endpoint, keyless).

Run:  python -m ch07_foundry.responses_tour {basic|structured|tools|stream|chat}
Each function takes the client as a parameter so tests can pass a fake.
"""
import json
import sys
from typing import Literal

from pydantic import BaseModel, Field

from common.settings import get_settings


# ---------------------------------------------------------------- 1. basic call
def basic(client, model: str) -> str:
    resp = client.responses.create(
        model=model,                               # the DEPLOYMENT name
        instructions="You are a concise Azure architect.",
        input="In two sentences: when should I use a private endpoint?",
        max_output_tokens=200,
    )
    print(f"[{resp.usage.input_tokens} in / {resp.usage.output_tokens} out]")
    return resp.output_text


# ---------------------------------------------------------------- 2. structured outputs
class Ticket(BaseModel):
    """Schema the model must follow exactly (strict JSON schema under the hood)."""
    category: Literal["billing", "outage", "access", "how-to", "other"]
    severity: Literal["sev1", "sev2", "sev3"]
    product: str = Field(description="Azure product named in the message, or 'unknown'")
    summary: str = Field(description="One sentence, no customer names")
    needs_human: bool


def structured(client, model: str, message: str) -> Ticket:
    resp = client.responses.parse(
        model=model,
        instructions="Triage the support message.",
        input=message,
        text_format=Ticket,                        # SDK converts to a strict json_schema
        max_output_tokens=300,
    )
    if resp.output_parsed is None:                 # refusal or filtered output
        raise ValueError("model returned no parsable output")
    return resp.output_parsed


# ---------------------------------------------------------------- 3. function calling
TOOLS = [{
    "type": "function",
    "name": "get_quota",
    "description": "Return remaining tokens-per-minute quota for a model in a region.",
    "strict": True,
    "parameters": {
        "type": "object",
        "properties": {
            "model": {"type": "string"},
            "region": {"type": "string", "description": "Azure region, e.g. swedencentral"},
        },
        "required": ["model", "region"],
        "additionalProperties": False,
    },
}]


def get_quota(model: str, region: str) -> dict:
    """Stand-in for `az cognitiveservices usage list`; a real tool calls ARM."""
    return {"model": model, "region": region, "limit_tpm": 450_000, "used_tpm": 300_000}


REGISTRY = {"get_quota": get_quota}


def dispatch(call) -> dict:
    """Execute one function_call output item safely and return its function_call_output."""
    fn = REGISTRY.get(call.name)
    try:
        args = json.loads(call.arguments)
        result = fn(**args) if fn else {"error": f"unknown tool {call.name}"}
    except (TypeError, ValueError) as exc:         # bad JSON or wrong arguments
        result = {"error": f"invalid arguments: {exc}"}
    return {"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(result)}


def tools(client, model: str, question: str, max_rounds: int = 4) -> str:
    resp = client.responses.create(model=model, input=question, tools=TOOLS)
    for _ in range(max_rounds):                    # bound the loop: never trust the model to stop
        calls = [item for item in resp.output if item.type == "function_call"]
        if not calls:
            return resp.output_text
        resp = client.responses.create(
            model=model, tools=TOOLS,
            previous_response_id=resp.id,          # server keeps the conversation state
            input=[dispatch(c) for c in calls],
        )
    raise RuntimeError("tool loop did not converge")


# ---------------------------------------------------------------- 4. streaming
def stream(client, model: str, question: str) -> str:
    parts: list[str] = []
    with client.responses.stream(model=model, input=question, max_output_tokens=400) as events:
        for event in events:
            if event.type == "response.output_text.delta":
                parts.append(event.delta)
                print(event.delta, end="", flush=True)
            elif event.type == "response.completed":
                u = event.response.usage
                print(f"\n[{u.input_tokens} in / {u.output_tokens} out]")
    return "".join(parts)


# ---------------------------------------------------------------- 5. Chat Completions, for comparison
def chat(client, model: str) -> str:
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": "You are a concise Azure architect."},
                  {"role": "user", "content": "In two sentences: when should I use a private endpoint?"}],
        max_completion_tokens=200,
    )
    return resp.choices[0].message.content


if __name__ == "__main__":
    from common.clients import openai_client

    c, m = openai_client(), get_settings().chat_deployment
    mode = sys.argv[1] if len(sys.argv) > 1 else "basic"
    if mode == "basic":
        print(basic(c, m))
    elif mode == "structured":
        print(structured(c, m, "Since 9:10 UTC every call to our gpt deployment in swedencentral "
                               "returns 503. Production is down!").model_dump_json(indent=2))
    elif mode == "tools":
        print(tools(c, m, "How much gpt-5-mini quota is left in swedencentral?"))
    elif mode == "stream":
        stream(c, m, "Explain Global Standard vs Data Zone Standard deployments.")
    elif mode == "chat":
        print(chat(c, m))
