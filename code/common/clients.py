"""Keyless client factories. Every client authenticates with Microsoft Entra ID
through DefaultAzureCredential: `az login` on a laptop, managed identity in
Azure. No API key appears anywhere in the companion code."""
from functools import lru_cache

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AsyncOpenAI, OpenAI

from common.settings import get_settings

# Token scope for Azure OpenAI v1 API calls with Entra ID (Microsoft Learn, 2026).
AI_SCOPE = "https://ai.azure.com/.default"


@lru_cache
def credential() -> DefaultAzureCredential:
    s = get_settings()
    # Pin the user-assigned identity when there is one; otherwise the chain
    # tries environment, workload identity, managed identity, then developer tools.
    return DefaultAzureCredential(managed_identity_client_id=s.azure_client_id)


@lru_cache
def openai_client() -> OpenAI:
    token_provider = get_bearer_token_provider(credential(), AI_SCOPE)
    return OpenAI(base_url=get_settings().openai_base_url, api_key=token_provider,
                  max_retries=3, timeout=60)


@lru_cache
def async_openai_client() -> AsyncOpenAI:
    from azure.identity.aio import DefaultAzureCredential as AsyncCredential
    from azure.identity.aio import get_bearer_token_provider as async_provider

    s = get_settings()
    cred = AsyncCredential(managed_identity_client_id=s.azure_client_id)
    return AsyncOpenAI(base_url=s.openai_base_url,
                       api_key=async_provider(cred, AI_SCOPE),
                       max_retries=3, timeout=60)


@lru_cache
def search_client(index_name: str | None = None):
    from azure.search.documents import SearchClient

    s = get_settings()
    return SearchClient(s.search_endpoint, index_name or s.search_index, credential())


@lru_cache
def project_client():
    from azure.ai.projects import AIProjectClient

    return AIProjectClient(endpoint=get_settings().project_endpoint, credential=credential())
