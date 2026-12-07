"""Lab 5: a FastAPI service that reaches Azure OpenAI, Blob Storage, and Key
Vault with its managed identity. There is no key, connection string, or
secret anywhere in this file or its configuration."""
from contextlib import asynccontextmanager
from functools import lru_cache

from azure.core.exceptions import ClientAuthenticationError, HttpResponseError, ResourceNotFoundError
from azure.keyvault.secrets import SecretClient
from azure.storage.blob import BlobServiceClient
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from common.clients import credential, openai_client
from common.settings import Settings, get_settings


@lru_cache
def blob_service() -> BlobServiceClient:
    return BlobServiceClient(get_settings().storage_account_url, credential=credential())


@lru_cache
def secret_client() -> SecretClient:
    return SecretClient(get_settings().key_vault_url, credential=credential())


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Warm the token cache once at start-up so the first request is not slow,
    # and fail fast if the identity has no access at all.
    credential().get_token("https://storage.azure.com/.default")
    yield


app = FastAPI(title="Keyless lab API", lifespan=lifespan)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class AskResponse(BaseModel):
    answer: str
    input_tokens: int
    output_tokens: int


@app.get("/healthz")
def healthz() -> dict:
    """Liveness: the process is up. Does not call dependencies."""
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, s: Settings = Depends(get_settings), client=Depends(openai_client)):
    resp = client.responses.create(
        model=s.chat_deployment,
        instructions="Answer in at most three sentences.",
        input=req.question,
        max_output_tokens=300,
    )
    return AskResponse(answer=resp.output_text, input_tokens=resp.usage.input_tokens,
                       output_tokens=resp.usage.output_tokens)


@app.get("/docs/{container}/{name}")
def read_doc(container: str, name: str, svc: BlobServiceClient = Depends(blob_service)):
    try:
        blob = svc.get_blob_client(container, name).download_blob(max_concurrency=2)
        return {"name": name, "bytes": blob.size, "preview": blob.readall()[:200].decode(errors="replace")}
    except ResourceNotFoundError:
        raise HTTPException(404, "blob not found")
    except (ClientAuthenticationError, HttpResponseError) as e:
        # 403 here almost always means a missing data-plane role or a network rule
        raise HTTPException(502, f"storage error: {e.__class__.__name__}")


@app.get("/config/{secret_name}")
def config_present(secret_name: str, kv: SecretClient = Depends(secret_client)):
    """Proves Key Vault access without ever returning the secret value."""
    try:
        props = kv.get_secret(secret_name).properties
        return {"name": secret_name, "version": props.version, "enabled": props.enabled}
    except ResourceNotFoundError:
        raise HTTPException(404, "secret not found")
