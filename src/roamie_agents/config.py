from typing import Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from roamie_agents.oauth import PLATFORM_MODEL_URL, OAuthClient


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ROAMIE_AGENTS_", frozen=True, extra="forbid")

    delegation_key: SecretStr = Field(min_length=32)
    api_key: SecretStr = Field(min_length=32)
    gateway_clients: dict[str, OAuthClient] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_workload_identities(self) -> Settings:
        subjects = {client.subject for client in self.gateway_clients.values()}
        clients = {client.client_id for client in self.gateway_clients.values()}
        if len(subjects) != len(self.gateway_clients) or len(clients) != len(self.gateway_clients):
            raise ValueError("each agent requires a distinct workload identity")
        return self

    weather_api_key: SecretStr | None = None
    open_meteo_self_hosted: bool = False
    open_meteo_api_key: SecretStr | None = Field(default=None, min_length=1)
    gateway_base_url: str = "http://ai-gateway.agentgateway-system.svc.cluster.local:8080/roamie/v1"
    gateway_model: str = "roamie-auto"
    mcp_gateway_origin: str = "https://mcp.tesserix.app"
    mcp_gateway_path: str = "/mcp/roamie/roamie-travel-mcp"
    mcp_tool: str = "travel_search"
    mcp_schema_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    max_in_flight: int = Field(default=8, ge=1, le=32)

    @model_validator(mode="after")
    def gateway_only(self) -> Self:
        if self.gateway_base_url not in (
            PLATFORM_MODEL_URL,
            "http://ai-gateway.agentgateway-system.svc.cluster.local:8080/roamie/v1",
        ):
            raise ValueError("Roamie model requests must use Agent Gateway")
        origin = urlsplit(self.mcp_gateway_origin)
        internal_gateway = (
            self.mcp_gateway_origin
            == "http://agentgateway-mcp.agentgateway-system.svc.cluster.local:8082"
        )
        if (origin.scheme != "https" and not internal_gateway) or not origin.hostname:
            raise ValueError("MCP gateway must use HTTPS or the exact internal mesh gateway")
        if origin.path not in ("", "/"):
            raise ValueError("MCP gateway must be an origin")
        if origin.username or origin.password or origin.query or origin.fragment:
            raise ValueError("invalid MCP gateway origin")
        if not self.mcp_gateway_path.startswith("/mcp/roamie/") or any(
            value in self.mcp_gateway_path for value in ("..", "?", "#", "%")
        ):
            raise ValueError("MCP route must belong to Roamie")
        return self
