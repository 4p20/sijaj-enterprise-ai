# دليل تدريب نموذج مخصص لنظام سياج (LoRA / QLoRA Starter Kit)

لأن جهازك الحالي يعمل بكرت **AMD Radeon RX 7900 XT** على Windows، أسرع وأنظف طريقة لتدريب نموذج مخصص على بياناتك المالية واللوجستية العربية هي:

1. **تجهيز البيانات محلياً بأمان (مع حذف تلقائي للبيانات السعودية الحساسة):**
   ```powershell
   .\.venv\Scripts\python.exe training\prepare_dataset.py --input my_qa.csv --output training\sijaj_train.jsonl
   ```
2. **التدريب السريع (~ساعتين) على GPU سحابي (Colab / RunPod — RTX 4090 أو A100):**
   - افتح **`training/sijaj_lora_unsloth.ipynb`** على Google Colab أو RunPod.
   - ارفع ملف `sijaj_train.jsonl` فقط (خالي تماماً من الهويات والآيبان بفضل `prepare_dataset.py`).
   - شغّل الخلايا — سيُدرّب **`Qwen/Qwen2.5-14B-Instruct`** (أو `7B`) ويُصدّر ملف **`sijaj-custom-q4_k_m.gguf`**.
3. **الاستيراد المحلي داخل سياج (100% بدون إنترنت):**
   - حمّل ملف `.gguf` إلى جهازك.
   - افتح **سياج ← النماذج المحلية ← إضافة نموذج محلي من جهازك (.gguf)**.
   - سيُشغّله محرك **Vulkan** على كرتك **RX 7900 XT** فوراً.
