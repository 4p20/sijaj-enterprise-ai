from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SetupStatusResponse(BaseModel):
    needs_setup: bool
    app_name: str
    version: str
    gateway_url: str
    lan_ip: str


class SetupAdminRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    username: str
    display_name: str
    role: Literal["admin", "employee"]
    is_active: bool
    created_at: str
    last_login_at: str | None = None


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserPublic


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["admin", "employee"] = "employee"


class UpdateUserRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    role: Literal["admin", "employee"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


class PairingCodeCreateRequest(BaseModel):
    label_hint: str = Field(default="", max_length=80)


class PairingCodeResponse(BaseModel):
    code: str
    expires_at: str
    label_hint: str
    gateway_url: str
    download_zip_url: str
    setup_script_url: str
    powershell_command: str


class NodePairRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)
    hostname: str = Field(min_length=1, max_length=120)
    display_name: str = Field(default="", max_length=120)
    lan_ip: str = Field(min_length=3, max_length=64)
    worker_port: int = Field(default=7701, ge=1024, le=65535)
    gpu_name: str = Field(default="CPU", max_length=200)
    gpu_vendor: Literal["nvidia", "amd", "intel", "cpu"] = "cpu"
    backend: Literal["cuda", "vulkan", "cpu"] = "cpu"
    vram_total_mb: int = Field(default=0, ge=0)
    vram_free_mb: int = Field(default=0, ge=0)
    ram_total_mb: int = Field(default=0, ge=0)
    ram_free_mb: int = Field(default=0, ge=0)
    cpu_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    disk_free_gb: float = Field(default=0.0, ge=0.0)
    recommended_ngl: int = Field(default=0, ge=0)
    recommended_ctx: int = Field(default=4096, ge=512)


class NodePairResponse(BaseModel):
    node_id: str
    node_token: str
    gateway_url: str
    auto_unload_minutes: int
    idle_threshold_seconds: int
    default_model: str | None = None


class NodeHeartbeatRequest(BaseModel):
    lan_ip: str | None = None
    worker_port: int | None = Field(default=None, ge=1024, le=65535)
    gpu_name: str | None = None
    gpu_vendor: Literal["nvidia", "amd", "intel", "cpu"] | None = None
    backend: Literal["cuda", "vulkan", "cpu"] | None = None
    vram_total_mb: int = Field(default=0, ge=0)
    vram_free_mb: int = Field(default=0, ge=0)
    ram_total_mb: int = Field(default=0, ge=0)
    ram_free_mb: int = Field(default=0, ge=0)
    cpu_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    disk_free_gb: float = Field(default=0.0, ge=0.0)
    idle_seconds: int = Field(default=0, ge=0)
    status: Literal["idle_ready", "busy_user", "inferring", "unloaded", "drained", "offline"] = "idle_ready"
    active_jobs: int = Field(default=0, ge=0)
    loaded_model: str = ""
    recommended_ngl: int = Field(default=0, ge=0)
    recommended_ctx: int = Field(default=4096, ge=512)
    tokens_per_sec_avg: float = Field(default=0.0, ge=0.0)


class ProviderCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider_type: Literal["openai_compatible", "anthropic", "gemini"]
    base_url: str = Field(min_length=4, max_length=500)
    model_name: str = Field(min_length=1, max_length=200)
    api_key: str = Field(min_length=4, max_length=500)
    is_default: bool = False
    is_enabled: bool = True
    max_context_tokens: int = Field(default=128000, ge=1024, le=4000000)


class ProviderUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    provider_type: Literal["openai_compatible", "anthropic", "gemini"] | None = None
    base_url: str | None = Field(default=None, min_length=4, max_length=500)
    model_name: str | None = Field(default=None, min_length=1, max_length=200)
    api_key: str | None = Field(default=None, min_length=4, max_length=500)
    is_default: bool | None = None
    is_enabled: bool | None = None
    max_context_tokens: int | None = Field(default=None, ge=1024, le=4000000)


class ModelAddRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=120, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field(min_length=2, max_length=160)
    filename: str = Field(min_length=5, max_length=200)
    family: str = Field(default="Custom", max_length=40)
    quantization: str = Field(default="Q4_K_M", max_length=32)
    params_label: str = Field(default="7B", max_length=32)
    active_params_label: str = Field(default="", max_length=32)
    is_moe: bool = False
    is_vision: bool = False
    mmproj_filename: str = Field(default="", max_length=200)
    mmproj_url: str = Field(default="", max_length=1000)
    size_bytes: int = Field(default=0, ge=0)
    min_ram_gb: float = Field(default=8.0, ge=1.0)
    min_vram_gb: float = Field(default=4.0, ge=0.0)
    download_url: str = Field(min_length=8, max_length=1000)
    sha256: str = Field(default="", max_length=128)
    arabic_score: int = Field(default=7, ge=1, le=10)
    quality_tier: str = Field(default="balanced", max_length=32)
    tier: Literal["eco", "balanced", "reasoning"] = "balanced"


class PolicyUpdateRequest(BaseModel):
    global_airgap: bool | None = None
    allow_direct_cloud: bool | None = None
    allow_masked_cloud_proxy: bool | None = None
    local_token_threshold: int | None = Field(default=None, ge=100, le=128000)
    idle_threshold_seconds: int | None = Field(default=None, ge=5, le=3600)
    auto_unload_minutes: int | None = Field(default=None, ge=1, le=240)
    ram_reserve_mb: int | None = Field(default=None, ge=1024, le=32768)
    pii_rules: dict[str, bool] | None = None
    custom_keywords: list[str] | None = None
    strict_sa_id_checksum: bool | None = None
    debug_outbound_payload: bool | None = None
    speculative_acceleration: bool | None = None


class DryRunRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100000)
    force_local: bool = False
    simulate_cloud_reply: str | None = None


class ConversationCreateRequest(BaseModel):
    title: str = Field(default="New Conversation", max_length=200)


class ChatSendRequest(BaseModel):
    conversation_id: str
    content: str = Field(min_length=1, max_length=200000)
    routing_mode: Literal["auto", "local", "cloud"] = "auto"
    force_local: bool = False
    force_cloud: bool = False
    domain_mode: Literal["general", "finance", "logistics", "contracts"] = "general"
    attachment_ids: list[str] = Field(default_factory=list)
    provider_id: str | None = None
    model_slug: str | None = None
    preferred_node_id: str | None = None
    debug_outbound_payload: bool = False


class PreviewRouteRequest(BaseModel):
    content: str = Field(default="", max_length=200000)
    routing_mode: Literal["auto", "local", "cloud"] = "auto"
    force_local: bool = False
    force_cloud: bool = False
    attachment_ids: list[str] = Field(default_factory=list)


class RpcCommandRequest(BaseModel):
    node_ids: list[str] = Field(min_length=1)
    model_filename: str = Field(min_length=1)
    ctx_size: int = Field(default=8192, ge=1024, le=131072)
    port: int = Field(default=18080, ge=1024, le=65535)
    rpc_port: int = Field(default=50052, ge=1024, le=65535)


class RouteDecision(BaseModel):
    route_path: Literal["LOCAL_LAN", "DIRECT_CLOUD", "MASKED_CLOUD_PROXY", "BLOCKED"]
    reason: str
    is_sensitive: bool
    estimated_tokens: int
    pii_counts: dict[str, int]
    scaling_needed: bool
    local_nodes_online: int
    cloud_provider_ready: bool
    details: dict[str, Any] = Field(default_factory=dict)


class ImportModelPathRequest(BaseModel):
    file_path: str = Field(min_length=3, max_length=1000)
    display_name: str = Field(default="", max_length=160)


class LocalModelLoadRequest(BaseModel):
    model: str = Field(min_length=1, max_length=300)


class OllamaPullRequest(BaseModel):
    model_name: str = Field(min_length=1, max_length=200)


class PeerConnectRequest(BaseModel):
    invite: str = Field(default="", max_length=500)
    gateway_url: str = Field(default="", max_length=400)
    pair_code: str = Field(default="", max_length=12)
    display_name: str = Field(default="", max_length=120)


class ToolCalculateRequest(BaseModel):
    tool: str = Field(min_length=2, max_length=80)
    params: dict[str, Any] = Field(default_factory=dict)


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=4, ge=1, le=20)


class ResolveHfRepoRequest(BaseModel):
    repo_or_url: str = Field(min_length=3, max_length=600)
