import React, { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, Eye, EyeOff, FileUp, Search, Trash2 } from "lucide-react";
import { apiRequest, KnowledgeDoc } from "../../lib/api";
import { useApp } from "../../store/appStore";

interface OcrStatus {
  primary_engine: string;
  rapidocr_ready: boolean;
  tesseract_ready: boolean;
  opencv_ready: boolean;
  pdf_render_ready: boolean;
  status: string;
}

interface SearchHit {
  chunk_id: string;
  title: string;
  filename: string;
  score: number;
  content: string;
}

export const AdminKnowledgeBase: React.FC = () => {
  const { t, notify } = useApp();
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [ocrStatus, setOcrStatus] = useState<OcrStatus | null>(null);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [dList, ocr] = await Promise.all([
        apiRequest<KnowledgeDoc[]>("/api/v1/admin/knowledge"),
        apiRequest<OcrStatus>("/api/v1/admin/ocr/status"),
      ]);
      setDocs(dList);
      setOcrStatus(ocr);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load knowledge base", "error");
    }
  }, [notify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleUpload = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploading(true);
    try {
      for (const file of Array.from(files)) {
        const form = new FormData();
        form.append("file", file);
        const res = await apiRequest<KnowledgeDoc>("/api/v1/admin/knowledge/upload", {
          method: "POST",
          body: form,
        });
        notify(`Indexed ${res.filename} (${res.chunk_count} chunks)`, "success");
      }
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Upload failed", "error");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const handleToggle = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/knowledge/${id}/toggle`, { method: "PATCH" });
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Toggle failed", "error");
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/knowledge/${id}`, { method: "DELETE" });
      notify("Document deleted", "success");
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed", "error");
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    try {
      const res = await apiRequest<SearchHit[]>("/api/v1/admin/knowledge/search", {
        method: "POST",
        body: JSON.stringify({ query: query.trim(), top_k: 4 }),
      });
      setHits(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Search failed", "error");
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("knowledgeTitle")}</h1>
          <p className="text-xs text-txtsecondary">{t("knowledgeDesc")}</p>
        </div>
        <div className="flex items-center gap-2">
          <input
            ref={fileRef}
            type="file"
            multiple
            accept=".pdf,.docx,.xlsx,.csv,.txt,.md,.png,.jpg,.jpeg,.webp,.bmp,.tiff"
            className="hidden"
            onChange={(e) => void handleUpload(e.target.files)}
          />
          <button
            type="button"
            disabled={uploading}
            onClick={() => fileRef.current?.click()}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext disabled:opacity-50"
          >
            <FileUp size={14} strokeWidth={1.5} />
            <span>{uploading ? "Indexing..." : "Upload Document / Image"}</span>
          </button>
        </div>
      </div>

      {/* OCR Engine Status Strip */}
      {ocrStatus && (
        <div className="bg-surface border border-subtle rounded-lg p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs font-mono">
          <div className="flex items-center gap-2">
            <span className={`w-2 h-2 rounded-full ${ocrStatus.status === "ready" ? "bg-[#10B981]" : "bg-[#F59E0B]"}`} />
            <span className="text-txtsecondary uppercase">{t("ocrEngineStatus")}:</span>
            <span className="text-txtprimary">{ocrStatus.primary_engine}</span>
          </div>
          <div className="flex flex-wrap gap-2 text-[11px] text-txtsecondary">
            <span>OpenCV: {ocrStatus.opencv_ready ? "OK" : "OFF"}</span>
            <span>·</span>
            <span>RapidOCR: {ocrStatus.rapidocr_ready ? "OK" : "OFF"}</span>
            <span>·</span>
            <span>PDF Render: {ocrStatus.pdf_render_ready ? "OK" : "OFF"}</span>
            <span>·</span>
            <span>Tesseract: {ocrStatus.tesseract_ready ? "OK" : "OPTIONAL"}</span>
          </div>
        </div>
      )}

      {/* Test Retrieval Bar */}
      <div className="bg-surface border border-subtle rounded-lg p-4 space-y-3">
        <form onSubmit={handleSearch} className="flex gap-2">
          <div className="flex-1 flex items-center gap-2 px-3 py-2 rounded-md bg-inputbg border border-subtle">
            <Search size={14} strokeWidth={1.5} className="text-txtmuted shrink-0" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("searchKnowledgePlaceholder")}
              className="w-full bg-transparent text-xs text-txtprimary placeholder:text-txtmuted focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={searching || !query.trim()}
            className="px-4 py-2 text-xs font-medium rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong disabled:opacity-40"
          >
            {searching ? "Searching..." : t("testRetrieval")}
          </button>
        </form>

        {hits.length > 0 && (
          <div className="space-y-2 pt-2 border-t border-subtle">
            {hits.map((h) => (
              <div key={h.chunk_id} className="p-3 rounded-md bg-inputbg border border-subtle space-y-1.5">
                <div className="flex items-center justify-between text-[11px] font-mono">
                  <span className="text-[#10B981]">{h.title}</span>
                  <span className="text-txtmuted tabular-nums">score: {h.score.toFixed(3)}</span>
                </div>
                <p className="text-xs text-txtsecondary whitespace-pre-wrap leading-relaxed line-clamp-5">
                  {h.content}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Indexed Documents */}
      <div className="bg-surface border border-subtle rounded-lg divide-y divide-subtle">
        {docs.length === 0 ? (
          <div className="p-10 text-center text-xs text-txtsecondary">No documents indexed yet.</div>
        ) : (
          docs.map((doc) => (
            <div key={doc.id} className="p-4 flex items-center justify-between gap-3 flex-wrap">
              <div className="flex items-center gap-3 min-w-0">
                <BookOpen size={15} strokeWidth={1.5} className={doc.is_active ? "text-[#10B981]" : "text-txtmuted"} />
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-medium text-txtprimary truncate">{doc.title}</span>
                    <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtmuted">
                      {doc.source_type === "system_pack" ? "STARTER PACK" : "UPLOAD"}
                    </span>
                  </div>
                  <div className="text-[11px] font-mono text-txtmuted tabular-nums">
                    {doc.filename} · {doc.chunk_count} chunks · {doc.char_count.toLocaleString()} chars
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => void handleToggle(doc.id)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs rounded border border-subtle bg-elevated text-txtsecondary hover:text-txtprimary"
                >
                  {doc.is_active ? <Eye size={12} strokeWidth={1.5} /> : <EyeOff size={12} strokeWidth={1.5} />}
                  <span>{doc.is_active ? "Active" : "Disabled"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete(doc.id)}
                  className="p-1.5 rounded border border-subtle text-txtmuted hover:text-[#EF4444]"
                >
                  <Trash2 size={13} strokeWidth={1.5} />
                </button>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
};
