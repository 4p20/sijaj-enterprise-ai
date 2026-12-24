from __future__ import annotations

import math
import re
import sqlite3
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from gateway.app import config
from gateway.app.db import db_session, utc_now_iso
from gateway.app.services.privacy_router import estimate_tokens


def normalize_ar_lexical(text: str) -> str:
    """Normalize Arabic variants (أ/إ/آ->ا, ة->ه, ى->ي), strip tashkeel/tatweel, lowercase Latin."""
    if not text:
        return ""
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", text)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    s = s.replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[^\w\u0600-\u06FF\s%]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _char_ngrams(text: str, n: int = 3) -> Counter[str]:
    norm = normalize_ar_lexical(text)
    if not norm:
        return Counter()
    tokens = norm.split()
    feats: Counter[str] = Counter()
    for tok in tokens:
        feats[f"w:{tok}"] += 1
        if len(tok) >= n:
            for i in range(len(tok) - n + 1):
                feats[tok[i : i + n]] += 1
    return feats


def _cosine_sim(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    mag_a = math.sqrt(sum(v * v for v in a.values()))
    mag_b = math.sqrt(sum(v * v for v in b.values()))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def chunk_markdown_semantic(text: str, target_tokens: int = 500, overlap_tokens: int = 80) -> list[str]:
    """
    Chunk Markdown/text semantically (~500 tokens, ~80 overlap) while keeping
    Markdown tables intact so rows never split mid-table.
    """
    blocks: list[str] = []
    lines = text.replace("\r\n", "\n").splitlines()
    cur: list[str] = []
    in_table = False

    def _flush_cur() -> None:
        if cur:
            block = "\n".join(cur).strip()
            if block:
                blocks.append(block)
            cur.clear()

    for line in lines:
        is_table_line = line.strip().startswith("|") and "|" in line.strip()[1:]
        is_heading = line.strip().startswith("#")
        if is_heading and cur:
            _flush_cur()
            cur.append(line)
            in_table = False
        elif is_table_line:
            if not in_table and cur:
                _flush_cur()
            in_table = True
            cur.append(line)
        else:
            if in_table:
                _flush_cur()
                in_table = False
            if not line.strip():
                if cur:
                    _flush_cur()
            else:
                cur.append(line)
    _flush_cur()

    chunks: list[str] = []
    buf: list[str] = []
    buf_tokens = 0
    for block in blocks:
        btoks = estimate_tokens(block)
        if buf and buf_tokens + btoks > target_tokens:
            chunks.append("\n\n".join(buf))
            # Retain trailing overlap blocks up to overlap_tokens
            overlap_buf: list[str] = []
            ov_toks = 0
            for prev in reversed(buf):
                pt = estimate_tokens(prev)
                if ov_toks + pt <= overlap_tokens:
                    overlap_buf.insert(0, prev)
                    ov_toks += pt
                else:
                    break
            buf = overlap_buf
            buf_tokens = ov_toks
        buf.append(block)
        buf_tokens += btoks
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks if chunks else ([text.strip()] if text.strip() else [])


def index_document(
    *,
    title: str,
    filename: str,
    text: str,
    source_type: str = "upload",
    created_by: str = "system",
) -> dict[str, Any]:
    doc_id = str(uuid.uuid4())
    chunks = chunk_markdown_semantic(text)
    now = utc_now_iso()

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO knowledge_docs (
                id, title, filename, source_type, is_active, chunk_count, char_count, created_by, created_at
            ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)
            """,
            (doc_id, title.strip() or filename, filename, source_type, len(chunks), len(text), created_by, now),
        )
        has_fts = _has_fts5_table(conn)
        for idx, ch in enumerate(chunks):
            cid = str(uuid.uuid4())
            norm = normalize_ar_lexical(ch)
            toks = estimate_tokens(ch)
            conn.execute(
                """
                INSERT INTO knowledge_chunks (id, doc_id, chunk_index, content, content_norm, token_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, doc_id, idx, ch, norm, toks),
            )
            if has_fts:
                conn.execute(
                    "INSERT INTO knowledge_chunks_fts (chunk_id, doc_id, content_norm) VALUES (?, ?, ?)",
                    (cid, doc_id, norm),
                )

    return {
        "id": doc_id,
        "title": title.strip() or filename,
        "filename": filename,
        "source_type": source_type,
        "is_active": True,
        "chunk_count": len(chunks),
        "char_count": len(text),
        "created_by": created_by,
        "created_at": now,
    }


def _has_fts5_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='knowledge_chunks_fts'"
    ).fetchone()
    return row is not None


def seed_starter_knowledge_packs() -> int:
    packs_dir: Path = config.REPO_ROOT / "gateway" / "knowledge_packs"
    if not packs_dir.exists():
        return 0
    titles = {
        "corporate_finance_sa.md": "Corporate Finance & Saudi VAT 15% (ZATCA)",
        "logistics_supply_chain.md": "Logistics, Incoterms 2020 & Supply Chain",
        "arabic_business_glossary.md": "Arabic/English Executive Business Glossary",
    }
    seeded = 0
    with db_session() as conn:
        existing = {
            r["filename"]
            for r in conn.execute("SELECT filename FROM knowledge_docs WHERE source_type = 'system_pack'").fetchall()
        }
    for md_file in sorted(packs_dir.glob("*.md")):
        if md_file.name in existing:
            continue
        text = md_file.read_text(encoding="utf-8", errors="replace")
        if text.strip():
            index_document(
                title=titles.get(md_file.name, md_file.stem.replace("_", " ").title()),
                filename=md_file.name,
                text=text,
                source_type="system_pack",
                created_by="system",
            )
            seeded += 1
    return seeded


def list_knowledge_docs() -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM knowledge_docs ORDER BY source_type ASC, created_at DESC").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["is_active"] = bool(item.get("is_active", 0))
        out.append(item)
    return out


def toggle_knowledge_doc(doc_id: str) -> dict[str, Any] | None:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
        if not row:
            return None
        new_active = 0 if row["is_active"] else 1
        conn.execute("UPDATE knowledge_docs SET is_active = ? WHERE id = ?", (new_active, doc_id))
        updated = dict(conn.execute("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone())
        updated["is_active"] = bool(updated["is_active"])
        return updated


def delete_knowledge_doc(doc_id: str) -> bool:
    with db_session() as conn:
        if _has_fts5_table(conn):
            conn.execute("DELETE FROM knowledge_chunks_fts WHERE doc_id = ?", (doc_id,))
        cur = conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
        return cur.rowcount > 0


def hybrid_search(query: str, top_k: int = 4) -> list[dict[str, Any]]:
    """
    Offline-first Hybrid Retrieval:
    Combines SQLite FTS5 BM25 lexical matching (Arabic-normalized) with
    word + char 3-gram cosine similarity across active documents.
    """
    q_norm = normalize_ar_lexical(query)
    if not q_norm:
        return []
    q_vec = _char_ngrams(q_norm)
    q_tokens = [tok for tok in q_norm.split() if len(tok) >= 2]

    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.doc_id, c.chunk_index, c.content, c.content_norm,
                   d.title, d.filename
            FROM knowledge_chunks c
            JOIN knowledge_docs d ON d.id = c.doc_id
            WHERE d.is_active = 1
            """
        ).fetchall()
        if not rows:
            return []

        bm25_scores: dict[str, float] = {}
        if _has_fts5_table(conn) and q_tokens:
            fts_query = " OR ".join(f'"{t}"' for t in q_tokens[:10])
            try:
                fts_rows = conn.execute(
                    """
                    SELECT chunk_id, bm25(knowledge_chunks_fts) AS rank
                    FROM knowledge_chunks_fts
                    WHERE knowledge_chunks_fts MATCH ?
                    LIMIT 40
                    """,
                    (fts_query,),
                ).fetchall()
                for fr in fts_rows:
                    # SQLite bm25 returns negative values (lower is better)
                    bm25_scores[fr["chunk_id"]] = max(0.0, -float(fr["rank"]))
            except sqlite3.OperationalError:
                pass

    max_bm25 = max(bm25_scores.values(), default=0.0)
    scored: list[dict[str, Any]] = []
    for row in rows:
        cid = row["id"]
        cos = _cosine_sim(q_vec, _char_ngrams(row["content_norm"]))
        lex_norm = (bm25_scores.get(cid, 0.0) / max_bm25) if max_bm25 > 0 else 0.0
        # Weighted hybrid score
        hybrid = (0.55 * lex_norm) + (0.45 * cos)
        if hybrid >= 0.08:
            scored.append(
                {
                    "chunk_id": cid,
                    "doc_id": row["doc_id"],
                    "title": row["title"],
                    "filename": row["filename"],
                    "score": round(hybrid, 3),
                    "content": row["content"],
                }
            )

    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:top_k]


def format_knowledge_context(chunks: list[dict[str, Any]]) -> str:
    if not chunks:
        return ""
    parts = ["<COMPANY_KNOWLEDGE>"]
    for idx, ch in enumerate(chunks, start=1):
        safe_title = str(ch.get("title") or ch.get("filename") or "Doc").replace('"', "'")
        parts.append(f'<SOURCE index="{idx}" title="{safe_title}" score="{ch["score"]}">\n{ch["content"]}\n</SOURCE>')
    parts.append("</COMPANY_KNOWLEDGE>")
    return "\n\n".join(parts)
