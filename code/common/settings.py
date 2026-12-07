"""Typed settings shared by every lab. Values come from environment variables
(or a local .env file), never from code. Nothing here is a secret: with
managed identity the app needs endpoints, not keys."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Microsoft Foundry resource and project
    foundry_resource: str = ""           # e.g. "contoso-foundry-dev"
    foundry_project: str = ""            # e.g. "rag-chatbot"
    chat_deployment: str = "gpt-5-mini"  # a DEPLOYMENT name, not a model name
    embed_deployment: str = "text-embedding-3-large"
    embed_dimensions: int = 1536

    # Data services
    search_endpoint: str = ""            # https://<name>.search.windows.net
    search_index: str = "docs-v1"
    storage_account_url: str = ""        # https://<name>.blob.core.windows.net
    key_vault_url: str = ""              # https://<name>.vault.azure.net
    cosmos_endpoint: str = ""            # https://<name>.documents.azure.com:443/
    redis_host: str = ""                 # <name>.<region>.redis.azure.net

    # Identity: client ID of a user-assigned managed identity, if one is used
    azure_client_id: str | None = None

    @property
    def openai_base_url(self) -> str:
        """v1 API endpoint: no api-version query parameter is needed."""
        return f"https://{self.foundry_resource}.openai.azure.com/openai/v1/"

    @property
    def services_endpoint(self) -> str:
        """Foundry Tools endpoint (Content Safety, Document Intelligence, Language, ...)."""
        return f"https://{self.foundry_resource}.cognitiveservices.azure.com/"

    @property
    def project_endpoint(self) -> str:
        return (f"https://{self.foundry_resource}.services.ai.azure.com"
                f"/api/projects/{self.foundry_project}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
