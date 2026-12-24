# SIYAJ (سياج) — Enterprise Local AI Desktop, Ollama-Style Runner & Privacy Proxy

## Download & Run in 1 Click (Windows 10/11 — Zero Node.js Needed)

**[Download SIYAJ-Windows.zip (Latest Release)](https://github.com/4p20/sijaj-enterprise-ai/releases/latest/download/SIYAJ-Windows.zip)**

1. Extract `SIYAJ-Windows.zip` anywhere (e.g. `Desktop\SIYAJ`).
2. Double-click **`Start-SIYAJ.bat`** — auto-installs Python if missing, creates a Desktop shortcut, and launches the frameless desktop app.
3. Open **Local Models (النماذج المحلية)** to:
   - Auto-install GPU-matched `llama-server.exe` (`CUDA` / `Vulkan` / `CPU`),
   - Download **Qwen 2.5 1.5B / 3B / 7B / 14B**, **Llama 3.2 3B**, or **DeepSeek R1 7B** in 1 click,
   - Import any existing `.gguf` file from your PC (or auto-scan Downloads / LM Studio / HuggingFace cache),
   - Use any installed **Ollama** model seamlessly.
4. Open **Connect Devices (ربط الأجهزة)** to link two laptops:
   - **Same Wi-Fi (LAN):** Click **Generate 6-Digit Code** and paste the `sijaj://...` invite into your friend's SIYAJ app.
   - **Different Wi-Fi (Free Internet Server):** Click **Start Free Internet Server** (zero-account Cloudflare Quick Tunnel) and send the generated `sijaj://https://...` invite code to your friend.

### تحميل وتشغيل سياج بضغطة واحدة (عربي)
1. حمّل ملف **[SIYAJ-Windows.zip](https://github.com/4p20/sijaj-enterprise-ai/releases/latest/download/SIYAJ-Windows.zip)** وفك الضغط.
2. اضغط ضغطتين على **`Start-SIYAJ.bat`**.
3. من **النماذج المحلية** حمّل نموذجاً أو أضف ملف `.gguf` من جهازك (أو استخدم Ollama مباشرة).
4. من **ربط الأجهزة** اربط جهازك بجهاز صديقك عبر نفس الواي فاي أو عبر **السيرفر المجاني** للإنترنت.

## Key Enterprise Capabilities
- **3-Path Fail-Closed Privacy Router**: `LOCAL_LAN`, `MASKED_CLOUD_PROXY`, `DIRECT_CLOUD`, plus Global Air-Gap Killswitch.
- **Saudi PII & Enterprise Tokenization**: National ID/Iqama, IBAN, VAT, CR, Saudi Phones, Emails, Arabic/EN Organizations, custom terms.
- **Financial Linear Scaling**: Random per-request `k`-factor preserves exact math over Cloud models with streaming SSE re-hydration and `0` raw leaks.
- **Idle-First Distributed Scheduler**: Select `Auto (Idle-First)`, `This PC`, or any connected peer device right from the Chat header.
- **Developer Mode:** Run `.\scripts\install-gateway.ps1` and `.\scripts\start-gateway.ps1` from source.
