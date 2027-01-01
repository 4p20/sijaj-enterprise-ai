export interface UserPublic {
  id: string;
  username: string;
  display_name: string;
  role: "admin" | "employee";
  is_active: boolean;
  created_at: string;
  last_login_at?: string | null;
}

export interface SetupStatus {
  needs_setup: boolean;
  app_name: string;
  version: string;
  gateway_url: string;
  lan_ip: string;
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export type RoutingMode = "auto" | "local" | "cloud";
export type DomainMode = "general" | "finance" | "logistics" | "contracts";

export interface AttachmentMeta {
  id: string;
  filename: string;
  size_bytes: number;
  tokens: number;
  chars?: number;
  is_sensitive?: boolean;
  pii_counts?: Record<string, number>;
  ocr_confidence?: number | null;
  ocr_engine?: string;
  preview_url?: string;
}

export interface EmailDraftItem {
  id: string;
  user_id: string;
  conversation_id: string;
  message_id: string;
  status: "pending_approval" | "sending" | "approved_sent" | "rejected" | "failed";
  to_addresses: string[];
  cc_addresses: string[];
  subject: string;
  body_text: string;
  in_reply_to_message_id?: string | null;
  sent_message_id?: string | null;
  error_message?: string;
  created_at: string;
  approved_at?: string | null;
  sent_at?: string | null;
}

export interface EmailConfigItem {
  id: string;
  user_id: string;
  email_address: string;
  display_name: string;
  provider_preset: "gmail" | "outlook" | "outlook_oauth" | "custom";
  smtp_host: string;
  smtp_port: number;
  smtp_security: "starttls" | "ssl";
  imap_host: string;
  imap_port: number;
  imap_security: "ssl" | "starttls";
  oauth_client_id?: string;
  oauth_tenant_id?: string;
  has_password: boolean;
  has_oauth_token?: boolean;
  token_expires_at?: string | null;
  auth_status?: "unverified" | "verified" | "failed";
  is_active: boolean;
  last_verified_at?: string | null;
  last_sync_at?: string | null;
  updated_at?: string;
}

export interface TrackedEmailThread {
  id: string;
  user_id: string;
  draft_id: string;
  subject: string;
  recipient_email: string;
  rfc_message_id: string;
  status: "awaiting_reply" | "replied" | "closed";
  reply_count: number;
  has_unread_reply: boolean;
  latest_reply_from: string;
  latest_reply_date: string;
  latest_reply_preview: string;
  last_checked_at?: string | null;
  created_at: string;
}

export interface InboxEmailMessage {
  uid: string;
  message_id: string;
  in_reply_to: string;
  references: string;
  from: string;
  from_address: string;
  subject: string;
  date: string;
  preview: string;
  body: string;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  attachments?: AttachmentMeta[];
  email_drafts?: EmailDraftItem[];
  route_path?: string;
  node_id?: string;
  node_name?: string;
  provider_name?: string;
  model_used?: string;
  redaction_summary?: Record<string, number>;
  scaling_applied?: boolean;
  extracted_chars?: number;
  extracted_tokens?: number;
  attached_files?: number;
  verified_tools?: string[];
  verified_calculations?: {
    income_statement?: {
      totals: Record<string, string>;
      top_branch_by_profit: string;
      top_branch_by_margin: string;
    };
    vat_invoices?: {
      count: number;
      totals: Record<string, string>;
    };
    executive_payroll?: {
      count: number;
      monthly_total: string;
      annual_bonus_total: string;
      annual_grand_total: string;
    };
  } | null;
  rag_sources?: string[];
  ocr_confidence?: number | null;
  outbound_masked_preview?: string;
  error_message?: string;
  ttft_ms?: number;
  tokens_per_sec?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  created_at: string;
}

export interface RouteDecision {
  route_path: "LOCAL_LAN" | "DIRECT_CLOUD" | "MASKED_CLOUD_PROXY" | "BLOCKED";
  reason: string;
  is_sensitive: boolean;
  estimated_tokens: number;
  pii_counts: Record<string, number>;
  scaling_needed: boolean;
  local_nodes_online: number;
  cloud_provider_ready: boolean;
}

export interface WorkerNode {
  id: string;
  hostname: string;
  display_name: string;
  lan_ip: string;
  worker_port: number;
  gpu_name: string;
  gpu_vendor: "nvidia" | "amd" | "intel" | "cpu";
  backend: "cuda" | "vulkan" | "cpu";
  vram_total_mb: number;
  vram_free_mb: number;
  ram_total_mb: number;
  ram_free_mb: number;
  cpu_percent: number;
  disk_free_gb: number;
  idle_seconds: number;
  status: "idle_ready" | "busy_user" | "inferring" | "unloaded" | "drained" | "offline";
  active_jobs: number;
  loaded_model: string;
  recommended_ngl: number;
  recommended_ctx: number;
  tokens_per_sec_avg: number;
  ewma_latency_ms: number;
  is_drained: boolean;
  auto_unload_minutes: number;
  last_heartbeat_at: string;
  score?: number | null;
}

export interface TelemetrySnapshot {
  online_nodes: number;
  idle_nodes: number;
  total_nodes: number;
  queue_depth: number;
  vram_total_mb: number;
  vram_free_mb: number;
  ram_total_mb: number;
  ram_free_mb: number;
  avg_tps: number;
  global_airgap: boolean;
  cloud_ready: boolean;
  cloud_provider: { name: string; model_name: string; provider_type: string } | null;
  active_node: {
    id: string;
    display_name: string;
    backend: string;
    status: string;
    loaded_model: string;
    vram_free_mb: number;
    vram_total_mb: number;
    ram_free_mb: number;
    ram_total_mb: number;
    tokens_per_sec_avg: number;
  } | null;
}

export interface CloudProvider {
  id: string;
  name: string;
  provider_type: "openai_compatible" | "anthropic" | "gemini";
  base_url: string;
  model_name: string;
  api_key_hint: string;
  is_default: boolean;
  is_enabled: boolean;
  max_context_tokens: number;
  last_test_status: string;
  last_test_latency_ms: number;
  created_at: string;
}

export interface ModelAdvisorInfo {
  memory_fit: "VRAM_FIT" | "HYBRID_FIT" | "CPU_ONLY" | "TOO_LARGE";
  fit_status: "optimal" | "good" | "tight" | "unsupported";
  required_gb: number;
  est_speed_band: string;
  quality_tier: string;
  arabic_score: number;
  load_balance_score: number;
  overall_score: number;
  recommendation_tag_ar: string;
  recommendation_tag_en: string;
  short_reason_ar: string;
  short_reason_en: string;
  is_best_overall: boolean;
  is_estimate: boolean;
}

export interface KnowledgeDoc {
  id: string;
  title: string;
  filename: string;
  source_type: string;
  is_active: boolean;
  chunk_count: number;
  char_count: number;
  created_by: string;
  created_at: string;
}

export interface ModelCatalogItem {
  id: string;
  slug: string;
  display_name: string;
  filename: string;
  family?: string;
  quantization: string;
  params_label: string;
  active_params_label?: string;
  is_moe: boolean;
  is_vision?: boolean;
  mmproj_filename?: string;
  size_bytes: number;
  min_ram_gb: number;
  min_vram_gb: number;
  download_url: string;
  sha256: string;
  is_cached: boolean;
  is_default_local: boolean;
  arabic_score?: number;
  quality_tier?: string;
  tier: "eco" | "balanced" | "reasoning";
  advisor?: ModelAdvisorInfo;
  download_progress?: {
    status: string;
    downloaded_bytes: number;
    total_bytes: number;
    percent: number;
    error: string;
  } | null;
}

export interface Policies {
  global_airgap: boolean;
  allow_direct_cloud: boolean;
  allow_masked_cloud_proxy: boolean;
  local_token_threshold: number;
  idle_threshold_seconds: number;
  auto_unload_minutes: number;
  ram_reserve_mb: number;
  pii_rules: Record<string, boolean>;
  custom_keywords: string[];
  strict_sa_id_checksum: boolean;
  debug_outbound_payload?: boolean;
}

export interface AuditLogRow {
  id: string;
  event_id: string;
  timestamp: string;
  username: string;
  action: string;
  route_path: string;
  node_id: string;
  provider_name: string;
  pii_counts: Record<string, number>;
  scaling_applied: boolean;
  payload_tokens: number;
  latency_ms: number;
  tokens_per_sec: number;
  status: string;
  detail_safe: string;
}

export interface PairingCodeData {
  code: string;
  expires_at: string;
  label_hint: string;
  gateway_url: string;
  download_zip_url: string;
  setup_script_url: string;
  powershell_command: string;
}

const TOKEN_KEY = "sijaj_jwt_token";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(init.headers);
  if (!(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const resp = await fetch(path, { ...init, headers });
  if (!resp.ok) {
    let message = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      if (data?.detail) {
        message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      // ignore
    }
    throw new Error(message);
  }
  if (resp.status === 204) {
    return {} as T;
  }
  return (await resp.json()) as T;
}

export interface StreamHandlers {
  onMeta?: (data: Record<string, unknown>) => void;
  onRedactionReceipt?: (data: Record<string, unknown>) => void;
  onStatus?: (data: { stage: string; message: string }) => void;
  onNode?: (data: Record<string, unknown>) => void;
  onQueue?: (data: { queue_position: number }) => void;
  onDelta?: (text: string) => void;
  onEmailDraftCreated?: (data: { message_id: string; draft: EmailDraftItem }) => void;
  onDone?: (data: Record<string, unknown>) => void;
  onError?: (message: string) => void;
}

export async function streamChatMessage(
  body: {
    conversation_id: string;
    content: string;
    routing_mode: RoutingMode;
    force_local: boolean;
    force_cloud?: boolean;
    domain_mode: DomainMode;
    attachment_ids: string[];
    model_slug?: string | null;
    preferred_node_id?: string | null;
    debug_outbound_payload?: boolean;
  },
  handlers: StreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const token = getStoredToken();
  const resp = await fetch("/api/v1/chat/send", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!resp.ok || !resp.body) {
    let message = `Stream request failed (${resp.status})`;
    try {
      const text = await resp.text();
      if (text) {
        try {
          const parsed = JSON.parse(text);
          if (parsed?.detail) {
            message = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
          } else {
            message = text.slice(0, 260);
          }
        } catch {
          message = text.slice(0, 260);
        }
      }
    } catch {
      // ignore body parse failure
    }
    throw new Error(message);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processBlock = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    const dataStr = dataLines.join("\n").trim();
    if (!dataStr) return;
    try {
      const parsed = JSON.parse(dataStr);
      if (eventName === "meta") handlers.onMeta?.(parsed);
      else if (eventName === "redaction_receipt") handlers.onRedactionReceipt?.(parsed);
      else if (eventName === "status") handlers.onStatus?.(parsed);
      else if (eventName === "node") handlers.onNode?.(parsed);
      else if (eventName === "queue") handlers.onQueue?.(parsed);
      else if (eventName === "delta") handlers.onDelta?.(parsed.text || "");
      else if (eventName === "email_draft_created") handlers.onEmailDraftCreated?.(parsed);
      else if (eventName === "done") handlers.onDone?.(parsed);
      else if (eventName === "error") handlers.onError?.(parsed.message || "Error");
    } catch {
      // ignore malformed frame
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 2);
      if (frame) processBlock(frame);
    }
  }
  const tail = decoder.decode();
  if (tail) buffer += tail.replace(/\r\n/g, "\n");
  if (buffer.trim()) {
    processBlock(buffer.trim());
  }
}

// ---------------------------------------------------------------------------
// SIYAJ v2.0 Types & Streaming Clients
// ---------------------------------------------------------------------------

export interface VerifiedFact {
  fact_id: string;
  label: string;
  value: string;
  numeric_value?: string | null;
  unit: string;
  source_ref: string;
  category: string;
  raw_text?: string;
}

export interface FlaggedNumber {
  token: string;
  raw_number: string;
  value: string;
  unit: string;
  context: string;
  nearest_fact_id: string | null;
  nearest_fact_label: string;
  nearest_fact_value: string;
  nearest_fact_unit: string;
  nearest_fact_source: string;
  reason: string;
}

export interface VerificationReport {
  status: "VERIFIED" | "FLAGGED" | "BLOCKED" | "PENDING";
  total_numbers_checked: number;
  verified_count: number;
  derived_count?: number;
  flagged_count: number;
  verified_numbers?: Array<Record<string, unknown>>;
  flagged_numbers: FlaggedNumber[];
  checked_at?: string;
  error?: string;
}

export interface PrivacyDiffSegment {
  line_num: number;
  before?: string;
  after: string;
  tokens_replaced: string[];
}

export interface PrivacyXRay {
  entities_by_type: Record<string, number>;
  entities_raw_keys?: Record<string, number>;
  total_entities_masked: number;
  scaling_applied: boolean;
  original_bytes: number;
  masked_bytes: number;
  original_chars: number;
  masked_chars: number;
  outbound_leakage: number;
  diff_segments: PrivacyDiffSegment[];
  masked_preview: string;
  original_preview?: string;
}

export interface WarRoomRiskItem {
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "INFO";
  category: string;
  title: string;
  detail: string;
  fact_ids?: string[];
}

export interface WarRoomDecisionBrief {
  winner: string;
  executive_summary: string;
  recommendation: string;
  trade_offs: string[];
  negotiation_levers: string[];
  split_award_option: string;
  cited_facts: string[];
  action_email?: {
    to: string[];
    subject: string;
    body: string;
  };
}

export interface WarRoomStageEvent {
  stage: string;
  step_order: number;
  label?: string;
  status?: string;
  duration_ms?: number;
  engine?: string;
  model_used?: string;
  node_name?: string;
  provider_name?: string;
  route_path?: string;
  tokens_per_sec?: number;
  context_used?: number;
  context_max?: number;
  verified_facts?: VerifiedFact[];
  fact_count?: number;
  domain_tools_used?: string[];
  risks?: WarRoomRiskItem[];
  decision_brief?: WarRoomDecisionBrief;
  verification_report?: VerificationReport;
  raw_text?: string;
  error?: string;
  // Privacy X-Ray fields on stage 2
  entities_by_type?: Record<string, number>;
  total_entities_masked?: number;
  scaling_applied?: boolean;
  original_bytes?: number;
  masked_bytes?: number;
  original_chars?: number;
  masked_chars?: number;
  outbound_leakage?: number;
  diff_segments?: PrivacyDiffSegment[];
  masked_preview?: string;
  original_preview?: string;
  [key: string]: unknown;
}

export async function streamWarRoomRun(
  body: FormData | Record<string, unknown>,
  handlers: {
    onRunStart?: (data: { run_id: string; documents: string[]; routing_mode: string; objective: string }) => void;
    onStageStart?: (data: { stage: string; step_order: number; label: string }) => void;
    onStageComplete?: (data: WarRoomStageEvent) => void;
    onRunComplete?: (data: Record<string, unknown>) => void;
    onError?: (data: { stage?: string; route_path?: string; message: string }) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const token = getStoredToken();
  const isForm = body instanceof FormData;
  const headers: Record<string, string> = {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
  if (!isForm) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch("/api/v1/war-room/run", {
    method: "POST",
    headers,
    body: isForm ? body : JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let message = `War Room request failed (${resp.status})`;
    try {
      const txt = await resp.text();
      if (txt) {
        const parsed = JSON.parse(txt);
        if (parsed?.detail) message = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
      }
    } catch {
      // ignore
    }
    throw new Error(message);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processBlock = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    const dataStr = dataLines.join("\n").trim();
    if (!dataStr) return;
    try {
      const parsed = JSON.parse(dataStr);
      if (eventName === "run_start") handlers.onRunStart?.(parsed);
      else if (eventName === "stage_start") handlers.onStageStart?.(parsed);
      else if (eventName === "stage_complete") handlers.onStageComplete?.(parsed);
      else if (eventName === "run_complete") handlers.onRunComplete?.(parsed);
      else if (eventName === "error") handlers.onError?.(parsed);
    } catch {
      // ignore malformed frame
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 2);
      if (frame) processBlock(frame);
    }
  }
  const tail = decoder.decode();
  if (tail) buffer += tail.replace(/\r\n/g, "\n");
  if (buffer.trim()) processBlock(buffer.trim());
}

export interface RadarFlag {
  id: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "INFO";
  flag_code: string;
  category: string;
  field: string;
  title: string;
  baseline_value: string;
  target_value: string;
  delta_amount: string;
  delta_pct: string;
  source_ref_a: string;
  source_ref_b: string;
  detail: string;
}

export interface RadarLineDiff {
  item: string;
  sku: string;
  status: string;
  qty_a: string;
  qty_b: string;
  unit_price_a: string;
  unit_price_b: string;
  total_a: string;
  total_b: string;
  delta_amount: string;
  delta_pct: string;
  currency: string;
}

export interface RadarIdentityCheck {
  field: string;
  label: string;
  status: "MATCH" | "MISMATCH" | "ONLY_IN_A" | "ONLY_IN_B";
  baseline_value: string;
  target_value: string;
}

export interface RadarCompareResponse {
  run_id: string;
  preset: string;
  filename_a: string;
  filename_b: string;
  kpis: {
    critical_flags: number;
    high_flags: number;
    medium_flags?: number;
    info_flags: number;
    total_variances: number;
    price_drift_sar: string;
    price_drift_pre_vat?: string;
    price_drift_pct: string;
    currency: string;
    identity_status: "FRAUD_ALERT" | "VERIFIED_MATCH" | "NOT_PRESENT";
    baseline_subtotal?: string;
    target_subtotal?: string;
    baseline_total: string;
    target_total: string;
    preset: string;
  };
  flags: RadarFlag[];
  line_diffs: RadarLineDiff[];
  identity_checks: RadarIdentityCheck[];
  verified_facts: VerifiedFact[];
  privacy_xray: PrivacyXRay;
  llm_summary: string;
  llm_blocked: boolean;
  llm_error: string;
  suggested_email: { to: string[]; subject: string; body: string };
  verification_report: VerificationReport;
  telemetry: Record<string, unknown>;
}

export interface AuditRunSummary {
  run_id: string;
  module: "war_room" | "radar" | "email_hitl" | "chat";
  user_id: string;
  username: string;
  title: string;
  timestamp: string;
  routing_mode: string;
  route_path: string;
  model_used: string;
  verification_status: string;
  entities_masked: number;
  outbound_leakage: number;
  verified_count: number;
  flagged_count: number;
  duration_ms: number;
  tokens_per_sec: number;
  hitl_draft_id: string;
  hitl_decision: string;
  hitl_actor: string;
  hitl_decided_at: string;
}

export interface AuditReplayEvent {
  id: string;
  step_order: number;
  stage_key: string;
  stage_title: string;
  status: string;
  timestamp: string;
  duration_ms: number;
  payload: Record<string, unknown>;
  has_encrypted_local_data: boolean;
}

export interface AuditRunDetail extends AuditRunSummary {
  privacy_summary: Partial<PrivacyXRay>;
  masked_payload_snapshot: string;
  has_encrypted_local_preview: boolean;
  verified_facts: VerifiedFact[];
  verification_report: VerificationReport;
  telemetry: Record<string, unknown>;
  result_summary: Record<string, unknown>;
  events: AuditReplayEvent[];
}
