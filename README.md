# SIYAJ (سياج) — Enterprise Local AI Gateway & Distributed LAN Worker Pool

Air-gapped Enterprise Local AI Gateway, Distributed Windows LAN Worker Pool, Saudi PII Privacy Proxy, and Reversible Financial Linear Scaling Engine.

## Key Capabilities

- **3-Path Fail-Closed Privacy Router**: Automatically routes requests across `LOCAL_LAN`, `MASKED_CLOUD_PROXY`, or `DIRECT_CLOUD` with a Global Air-Gap Killswitch.
- **Saudi PII & Enterprise Tokenization**: Reversible request-scoped masking for Saudi National ID/Iqama (`[ID_n]`), IBAN (`[IBAN_n]`), VAT (`[VAT_n]`), Commercial Reg (`[CR_n]`), Saudi Phones (`[PHONE_n]`), Emails (`[EMAIL_n]`), Arabic/English Organizations (`[ORG_n]`), and custom confidential terms (`[TERM_n]`).
- **Financial Linear Scaling**: Cryptographically secure per-request random scaling factor `k` preserves exact financial arithmetic over Cloud models while never exposing true amounts, percentages, years, or unit counts — re-hydrated seamlessly chunk-by-chunk via `StreamRehydrator`.
- **Fail-Closed Leak Gate**: Scans every outbound masked payload before any Cloud call; aborts immediately on any leak and falls back to `LOCAL_LAN`.
- **Idle-First Distributed LAN Scheduler**: Pairs multiple Windows laptops (`CUDA`, `Vulkan`, `CPU`) via 6-digit single-use codes, dispatches heavy jobs to idle machines first, auto-unloads VRAM/RAM on inactivity, and serves GGUF models over LAN HTTP Range cache.
- **1-Click Worker Distribution**: Download ready-to-run `sijaj-worker.zip` directly from `/download/worker.zip` or GitHub Releases.

## Quick Start (Windows PowerShell)

```powershell
# 1. Install & build Gateway + Frontend
.\scripts\install-gateway.ps1

# 2. Launch Control Plane + Frameless Desktop Window
.\scripts\start-gateway.ps1
```

## Pair Laptop 2 (LAN Worker)

Open **Admin Console → Fleet & Nodes → + Add Laptop**, download `sijaj-worker.zip` (or run the generated PowerShell command), enter the 6-digit code, and the laptop joins the encrypted LAN cluster automatically.
