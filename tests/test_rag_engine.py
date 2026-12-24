from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP_DIR = Path(tempfile.mkdtemp(prefix="sijaj_rag_test_"))
os.environ["SIYAJ_DATA_DIR"] = str(_TMP_DIR)
os.environ["SIYAJ_DB_PATH"] = str(_TMP_DIR / "rag_test.db")

from gateway.app.db import DEFAULT_POLICIES, init_db  # noqa: E402
from gateway.app.services.privacy_router import prepare_masked_payload  # noqa: E402
from gateway.app.services.rag_engine import (  # noqa: E402
    format_knowledge_context,
    hybrid_search,
    normalize_ar_lexical,
    seed_starter_knowledge_packs,
)


def test_arabic_normalization_and_knowledge_pack_retrieval():
    db_file = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (db_file, Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(db_file)

    seeded = seed_starter_knowledge_packs()
    assert seeded == 3

    # Arabic normalization: أ/إ/آ -> ا, ة -> ه, ى -> ي, tashkeel removed
    assert normalize_ar_lexical("الإِيرَاداتُ المَالِيّةُ") == normalize_ar_lexical("الايرادات الماليه")

    # Retrieve Incoterms CIF vs FOB
    hits_incoterms = hybrid_search("الفرق بين CIF و FOB في الشحن البحري", top_k=3)
    assert len(hits_incoterms) >= 1
    assert any("logistics" in h["filename"] for h in hits_incoterms)

    # Retrieve Saudi VAT 15%
    hits_vat = hybrid_search("ضريبة القيمة المضافة السعودية 15% فاتورة زاتكا", top_k=3)
    assert len(hits_vat) >= 1
    assert any("corporate_finance" in h["filename"] for h in hits_vat)

    ctx = format_knowledge_context(hits_vat)
    assert "<COMPANY_KNOWLEDGE>" in ctx
    assert "</COMPANY_KNOWLEDGE>" in ctx

    # Ensure retrieved context passes cleanly through privacy masking gate
    masked, vault = prepare_masked_payload(ctx + " IBAN: SA4420000001234567890123", dict(DEFAULT_POLICIES))
    assert "SA4420000001234567890123" not in masked
    vault.wipe()
