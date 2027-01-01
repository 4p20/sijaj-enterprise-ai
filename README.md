# SIYAJ v2.0.0 (سياج)

**Zero-Trust Enterprise Local AI Gateway, Privacy Proxy, Executive War Room, Red-Flag Radar & Audit Replay Black Box**

SIYAJ runs locally on your Windows workstation or LAN GPU cluster with **fail-closed privacy routing**, deterministic `Decimal` financial/document math (Arabic RTL PDF, Excel formulas, CSV, OCR), **Human-in-the-Loop (HITL) personal email automation**, and the **v2.0 Intelligence Suite**.

---

## Architecture

```mermaid
flowchart LR
    U[User / Executive UI<br/>RTL Arabic & LTR English] --> G[SIYAJ FastAPI Gateway<br/>v2.0.0]

    subgraph Core["Shared Deterministic Engine (100% Python, 0% LLM)"]
        FL[Fact & Evidence Ledger<br/>PDF / XLSX Formulas / CSV / OCR]
        NV[Post-Generation Number Verifier<br/>VERIFIED vs FLAGGED]
        PX[Live Privacy X-Ray Diff<br/>Saudi PII + Linear Scaling]
    end

    G --> FL
    G --> PX
    G --> R[3-Path Privacy Router<br/>Fail-Closed / No Silent Fallback]

    R -->|LOCAL_LAN| L[Single-Model Local Runner<br/>llama.cpp / Ollama / LAN Peers]
    R -->|MASKED_CLOUD_PROXY| C[Cloud LLM Provider<br/>Zero Raw PII + k-factor Scaling]
    R -->|BLOCKED| B[Hard Abort<br/>Global Air-Gap / Missing Provider]

    L --> NV
    C --> NV
    NV --> WR[War Room<br/>5-Stage SSE Pipeline]
    NV --> RR[Red-Flag Radar<br/>2-File Diff & IBAN Fraud]
    NV --> HITL[HITL Email Agent<br/>SMTP/IMAP + Microsoft OAuth 2.0]
    WR --> AR[(SQLite Audit Replay<br/>Fernet-Encrypted Previews)]
    RR --> AR
    HITL --> AR
```

---

## What's New in v2.0.0

### 1. Executive War Room + Live X-Ray Privacy Glass
- **Sequential Single-Model SSE Pipeline** (`POST /api/v1/war-room/run`): optimized for 20GB VRAM workstations (zero VRAM thrashing) or Masked Cloud Proxy:
  1. `extract_and_math` (100% Python): Parses PDF, XLSX (with pure-Python `Decimal` formula evaluation), CSV, DOCX, and images into a citable `verified_facts` ledger (`F-01`, `F-02`, ...).
  2. `privacy_xray` (100% Python): Generates a live Before/After diff across `IBAN`, `CR`, `VAT`, `PHONE`, `EMAIL`, `NATIONAL_ID`, `NAME`, `ORG`, `CUSTOM_TERM`, and `SCALED_AMOUNT`, proving `0` raw identifiers left local hardware.
  3. `risk_analyst` (LLM Pass 1): Structured commercial/legal/financial/operational risks citing `[F-XX]` evidence IDs.
  4. `decision_strategist` (LLM Pass 2): Actionable Decision Brief (winner, trade-offs, negotiation levers, split award option) on the same loaded model.
  5. `number_verifier` (100% Python Gate): Audits every numeric figure/percentage in Pass 1 & 2 against the ledger; ungrounded numbers are visibly highlighted as `UNVERIFIED` with tooltips showing the nearest verified Python figure.
- **Action Bridge**: One-click **Draft Negotiation / Action Email** routes straight into SIYAJ's existing HITL Email Approval Card (never auto-sends).

### 2. Red-Flag Radar (2-File Diff & 3-Way Match)
- Compare any two documents (`PO vs Invoice`, `RFQ vs Quote`, `Contract v1 vs v2`) via `POST /api/v1/radar/compare`:
  - **Fraud / Identity Tampering (`CRITICAL_FRAUD_FLAG`)**: Detects any change in `IBAN`, `CR`, `VAT`, supplier email domain, or beneficiary bank name.
  - **Financial & Line-Item Variances (`Decimal`)**: Unit price hikes (`Δ SAR` & `Δ %`), quantity mismatches, hidden shipping/added charges, removed items, 15% Saudi VAT errors, and grand total drift.
  - **Commercial Term Shifts (`TERM_SHIFT`)**: Payment term downgrades (e.g., `Net 45` → `50% Upfront`), lead-time extensions, currency changes, and Incoterms shifts.
- One-click **Draft Dispute / Clarification Email** routes into HITL approval.

### 3. Audit Replay Black Box
- Immutable SQLite timeline (`audit_runs` & `audit_events`) recording every War Room run, Red-Flag Radar comparison, and HITL email decision (`APPROVED_SENT` / `EDITED` / `REJECTED` + actor + timestamp).
- **Zero Plaintext PII on Disk**: Stores only masked snapshots and PII-scrubbed facts; any local-only raw preview is encrypted at rest using SIYAJ's **Fernet** master key.
- RBAC-scoped filtering (`GET /api/v1/audit/runs`) + leak-free compliance exports (`JSON` and printable `HTML`).

---

## Core Enterprise Capabilities (Preserved 100%)
- **3-Path Fail-Closed Privacy Router**: `LOCAL_LAN`, `MASKED_CLOUD_PROXY`, `DIRECT_CLOUD`, plus Global Air-Gap Killswitch — strictly **no silent fallback to Local** in Cloud mode.
- **Saudi PII Tokenization & Linear Financial Scaling**: Random per-request `k`-factor preserves arithmetic over Cloud models with streaming SSE re-hydration and `0` raw leaks.
- **Arabic RTL PDF & OCR Engine**: Restores visual-order Arabic Presentation Forms & RTL table columns, protects 24-character Saudi IBANs, and supports scanned images with `PP-OCRv5` / `RapidOCR`.
- **Per-User HITL Email Agent**: Encrypted SMTP/IMAP and **Microsoft OAuth 2.0 (PKCE + Graph API)** for Outlook/M365.
- **Hybrid Offline RAG + Idle-First LAN Scheduler**: SQLite FTS5 Arabic/EN knowledge retrieval and multi-laptop GPU/VRAM scheduling.

---

## Quick Start (Windows — Native PowerShell)

### Option A: One-Click Release Bundle
1. Download **[SIYAJ-Windows.zip](https://github.com/4p20/sijaj-enterprise-ai/releases/latest/download/SIYAJ-Windows.zip)** and extract it (for example, to `C:\SIYAJ`).
2. Double-click **`Start-SIYAJ.bat`** to install dependencies (if needed) and launch the Control Plane.

### Option B: Developer Mode (Windows PowerShell)
```powershell
git clone https://github.com/4p20/sijaj-enterprise-ai.git
Set-Location .\sijaj-enterprise-ai

# Install gateway Python environment
.\scripts\install-gateway.ps1

# Build frontend production bundle
Set-Location .\frontend
npm ci
npm run build
Set-Location ..

# Start SIYAJ Gateway (http://127.0.0.1:7700)
.\scripts\start-gateway.ps1
```

### Run Verification Suite (Windows PowerShell)
```powershell
.\.venv\Scripts\python.exe -m pytest -v
Set-Location .\frontend
npx tsc --noEmit
npm run build
Set-Location ..
```

---

## Privacy & Security Guarantee
- `.env`, `gateway/data/`, `*.db`, `.secret.key`, `.jwt.key`, and local `.gguf` weights are excluded via `.gitignore`.
- API keys, email passwords, OAuth tokens, and local-only audit previews are **Fernet-encrypted** at rest.
- Emails are **never** sent automatically; every outbound draft requires explicit human review and approval.

---

## التشغيل السريع (عربي — Windows PowerShell)
1. شغّل `.\scripts\install-gateway.ps1` ثم `.\scripts\start-gateway.ps1` من مجلد المشروع في PowerShell.
2. افتح الواجهة من المتصفح على `http://127.0.0.1:7700`.
3. من القائمة الجانبية ادخل مباشرة إلى **غرفة العمليات (War Room)** أو **رادار المخاطر (Red-Flag Radar)** أو **الصندوق الأسود للتدقيق (Audit Replay)**.
4. راجع ملف [CHANGELOG.md](./CHANGELOG.md) لتفاصيل جميع التحديثات في الإصدار `2.0.0`.
