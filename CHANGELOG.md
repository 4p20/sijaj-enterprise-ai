# Changelog

All notable changes to **SIYAJ (سياج)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [2.0.1] — 2027-01-02

### Fixed
- **Metadata-Above-Table Excel Header Detection (`doc_parser.py` & `fact_ledger.py`)**: Generic header-row scoring splits top title banners and `Key: Value` metadata blocks cleanly from the true line-item header row so PO/Invoice spreadsheets never mislabel columns as `تاريخ المستند` or `2027-01-02`.
- **Red-Flag Radar Line-Item Diff & Grand Total Drift (`radar_diff.py` & `routers/radar.py`)**: Excludes summary total rows (`الإجمالي الكلي`, `Grand Total`) from line-item alignment, computes exact `Decimal` deltas for Unit Price Hikes (`+5,400 SAR (+450/unit)`, `+10%`), Quantity Mismatches, Added/Unapproved Line Items (`HIGH`), Missing Line Items (`MEDIUM`), Payment Term downgrades (`Due in 5 Days` vs `Net 45`), and both pre-VAT & incl.-VAT Grand Total drift (`+12,000` pre-VAT / `+13,800` incl. VAT, `+14.02%`). Enforces Arabic language parity and defaults dispute emails to the verified Baseline email.
- **Privacy `CR` vs `NATIONAL_ID` Classification (`pii_engine.py`)**: Classifies 10-digit Commercial Registration numbers adjacent to `السجل التجاري`/`CR` (including pipe/table/KV separators) and `1010`/`2050`/`4030` numbers in commercial header context under `CR` rather than `NATIONAL_ID` while preserving full masking.
- **War Room Risk Coverage & Unit/Summary/Truncation Fixes (`fact_ledger.py`, `number_verifier.py`, `war_room.py`)**: Currency headers containing `%` (`ضريبة 15% (SAR)`) are tagged `SAR` (not `%`); added `SUMIF`/`AVERAGEIF`/`COUNTIF` evaluation, top-level RFQ supplier bundle & Split Award summaries, multi-sheet non-truncation, Arabic language parity, and explicit payment-term & cheapest-supplier lead-time risk instructions.
- **Audit Replay HITL Recording (`audit_replay.py`, `email_agent.py`, `email_routes.py`, `EmailDraftCard.tsx`, `AuditReplayView.tsx`)**: Added `POST /api/v1/user/email/drafts/{draft_id}/edit` so editing, rejecting, or approving/sending a HITL draft from War Room or Red-Flag Radar always updates `hitl_decision`, `hitl_actor`, and `hitl_decided_at` on the linked `audit_runs` row and HTML export.

## [2.0.0] — 2027-01-01

### Added
- **Shared Deterministic Core (`gateway/app/services/`)**:
  - `fact_ledger.py`: Generic `Decimal` Fact & Evidence Engine (`F-01`, `F-02`, ...) supporting PDF tables, CSV/TSV, OCR images, `domain_tools.py`, and a safe pure-Python Excel formula evaluator (`=SUM`, `=AVERAGE`, `=MIN`, `=MAX`, `=ROUND`, `=IF`, arithmetic & cell ranges even without cached values).
  - `number_verifier.py`: Post-generation deterministic numeric auditor validating LLM outputs against `verified_facts` plus 1-step derivations (sums, deltas, percentage shifts, 15% Saudi VAT) and flagging ungrounded numbers with nearest verified Python figures.
  - `privacy_xray.py`: Inspectable Before/After Diff wrapping SIYAJ's Privacy Proxy across `IBAN`, `CR`, `VAT`, `PHONE`, `EMAIL`, `NATIONAL_ID`, `NAME`, `ORG`, `CUSTOM_TERM`, and `SCALED_AMOUNT` with exact byte counts and `outbound_leakage: 0`.
  - `inference_bridge.py`: Sequential single-model runner for local GPUs (zero VRAM thrashing) and Masked Cloud Proxy with strict fail-closed routing.
- **SIYAJ War Room + Live X-Ray Privacy Glass**:
  - `POST /api/v1/war-room/run` SSE streaming 5 genuine stages (`extract_and_math` → `privacy_xray` → `risk_analyst` → `decision_strategist` → `number_verifier`) with exact `duration_ms`, model name, `tok/s`, and context usage.
  - `POST /api/v1/war-room/draft-email` HITL action bridge into SIYAJ's existing Email Approval Card.
  - `WarRoomView.tsx`: Ollama/Linear/Vercel matte workspace with expandable `Inspect JSON` drawers, clickable `[F-XX]` evidence pills, `UNVERIFIED` red tooltip badges, and toggleable side-by-side Live X-Ray Privacy Glass.
- **SIYAJ Red-Flag Radar (2-File Diff & 3-Way Match)**:
  - `radar_diff.py` & `POST /api/v1/radar/compare`: Deterministic comparison of any two documents (`PO vs Invoice`, `RFQ vs Quote`, `Contract v1 vs v2`) detecting `CRITICAL_FRAUD_FLAG` tampering (IBAN, CR, VAT, email domain, bank name), unit price hikes (`Δ SAR` & `Δ %`), quantity mismatches, hidden shipping/added fees, 15% VAT discrepancies, and commercial term shifts (`Net 45` → `50% Upfront`, lead time, currency, Incoterms).
  - `POST /api/v1/radar/draft-email` HITL dispute/clarification draft bridge.
  - `RedFlagRadarView.tsx`: Dual dropzone, preset pills, KPI strip, matte fraud alert banner, and severity-filtered side-by-side diff table.
- **SIYAJ Audit Replay (Decision Black Box)**:
  - Non-destructive SQLite schema migration adding `audit_runs` and `audit_events` tables.
  - `audit_replay.py` & `gateway/app/routers/audit_replay.py`: RBAC-scoped `GET /api/v1/audit/runs`, `GET /api/v1/audit/runs/{run_id}`, and `GET /api/v1/audit/runs/{run_id}/export` (`json` & printable `html`).
  - Automatic HITL decision tracking (`APPROVED_SENT` / `EDITED` / `REJECTED` + actor + timestamp) wired into `email_agent.py`.
  - `AuditReplayView.tsx`: Master-detail replayable timeline inspector.
- **Shared Frontend Primitives & Navigation**:
  - `WorkspaceNavHeader.tsx` and `VerifiedNumberText.tsx` with full Arabic RTL & English LTR parity and `tabular-nums` on every metric.
  - `Intelligence Suite` sidebar switcher and `Ctrl+K` Command Palette entries.
- **Verification Suite (`tests/test_sijaj_v2.py`)**:
  - End-to-end tests covering XLSX formula evaluation, hallucination catching, Privacy X-Ray zero leakage, IBAN fraud + price hike + term shift detection, 5-stage War Room SSE + Cloud no-fallback policy, Fernet encryption in raw SQLite, RBAC isolation, and leak-free JSON/HTML exports.

### Changed
- Bumped application version to `2.0.0` across `gateway/app/config.py`, `frontend/package.json`, `frontend/package-lock.json`, and UI version badges.
- Updated `README.md` with Mermaid architecture diagram, v2.0 feature breakdown, and native Windows PowerShell setup instructions.

### Fixed
- Hardened word-boundary regexes in `fact_ledger.py` and `radar_diff.py` so `Subtotal` never triggers `Total` pattern matches.

### Security & Privacy
- Raw local previews stored in `audit_runs.local_preview_encrypted` and `audit_events.encrypted_local_json` are strictly **Fernet-encrypted** at rest; masked snapshots and PII-scrubbed facts contain zero plaintext sensitive identifiers or scaling factors (`k`).
- Audit exports (`json` and printable `html`) never emit decrypted raw PII.
- Cloud mode in War Room and Red-Flag Radar strictly honors fail-closed policy with **zero silent fallback to Local**.
- HITL email drafts never auto-send; every outbound email requires explicit human approval.

## [1.1.0] — Previous Release
- RTL Arabic PDF table restoration, `PP-OCRv5` Arabic/EN OCR, 24B–32B/MoE catalog, per-user SMTP/IMAP email agent, Microsoft OAuth 2.0 (PKCE + Graph API), strict Cloud no-fallback policy, and pipe-table-first verified math.

## [1.0.0] — Initial Release
- 3-path fail-closed privacy router (`LOCAL_LAN`, `MASKED_CLOUD_PROXY`, `DIRECT_CLOUD`), Saudi PII tokenization, linear financial scaling with SSE re-hydration, idle-first LAN scheduler, and standalone local runner.
