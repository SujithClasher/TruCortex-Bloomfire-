"""Document ingestion pipeline: PyMuPDF, Tesseract OCR fallback, lazy Docling, DOCX/PPTX/XLSX.

All file bytes are handled strictly in memory (io.BytesIO) and persisted only to Supabase Storage.
"""

from __future__ import annotations

import gc
import io
import mimetypes
import re
import uuid
from typing import Any

from services.embeddings import embed_documents
from services.roleshield import allowed_roles_for_tag, detect_section_tag
from services.supabase_client import insert_chunks_batch, insert_document, upload_bytes


def _chunk_paragraphs_by_words(
    text: str,
    target_words: int = 380,
    max_words: int = 450,
    overlap_words: int = 60,
) -> list[str]:
    """Heading/paragraph-aware word chunking (~350-450 words with ~60-word overlap)."""
    cleaned = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    if not cleaned:
        return []

    raw_words = cleaned.split()
    if len(raw_words) <= max_words:
        return [cleaned]

    # Split into paragraphs (or lines when PDFs use single newlines)
    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    if len(paragraphs) == 1:
        paragraphs = [p.strip() for p in cleaned.splitlines() if p.strip()]

    chunks: list[str] = []
    current_paras: list[str] = []
    current_words = 0

    for para in paragraphs:
        p_words = para.split()
        # Handle oversized single paragraph by slicing into word windows
        if len(p_words) > max_words:
            if current_paras:
                chunks.append("\n\n".join(current_paras))
                current_paras = []
                current_words = 0
            step = max(1, target_words - overlap_words)
            for start in range(0, len(p_words), step):
                window = p_words[start : start + max_words]
                if window:
                    chunks.append(" ".join(window))
                if start + max_words >= len(p_words):
                    break
            continue

        if current_paras and (current_words + len(p_words) > max_words or current_words >= target_words):
            chunk_text = "\n\n".join(current_paras)
            chunks.append(chunk_text)
            tail_words = chunk_text.split()[-overlap_words:] if overlap_words > 0 else []
            overlap_prefix = " ".join(tail_words)
            current_paras = ([overlap_prefix] if overlap_prefix else []) + [para]
            current_words = len(tail_words) + len(p_words)
        else:
            current_paras.append(para)
            current_words += len(p_words)

    if current_paras:
        chunks.append("\n\n".join(current_paras))
    return chunks


# Keep legacy alias for backwards compatibility
def _chunk_text(text: str, max_chars: int = 1800, overlap: int = 200) -> list[str]:
    return _chunk_paragraphs_by_words(text, target_words=380, max_words=450, overlap_words=60)


def format_chunk_with_metadata(
    *,
    title: str,
    version: str,
    product_line: str,
    status: str,
    page_or_slide: int,
    section_tag: str,
    text: str,
) -> str:
    """Prepend structured metadata header to a chunk prior to embedding."""
    header = (
        f"[Doc: {title} | Version: {version} | Product: {product_line} | "
        f"Status: {status} | Ref: Page/Slide {page_or_slide} | Tag: {section_tag}]"
    )
    return f"{header}\n{text.strip()}"


def build_enriched_chunks(
    *,
    segments: list[dict[str, Any]],
    file_ext: str,
    title: str,
    version: str,
    product_line: str,
    status: str,
    allowed_roles: list[str],
) -> tuple[list[dict[str, Any]], bool]:
    """Chunk segments (1 slide = 1 chunk for PPTX; 350-450w for PDF/DOCX) and embed."""
    ext = file_ext.lower().lstrip(".")
    raw_records: list[dict[str, Any]] = []
    has_restricted = False

    for seg in segments:
        seg_num = int(seg["page_or_slide"])
        seg_text = seg["text"].strip()
        if not seg_text:
            continue
        tag = detect_section_tag(seg_text)
        if tag != "GENERAL":
            has_restricted = True
        chunk_roles = allowed_roles_for_tag(tag, allowed_roles)

        # PPTX: strictly 1 slide = 1 chunk; PDF/DOCX/others: paragraph-aware 350-450w
        if ext == "pptx":
            sub_chunks = [seg_text]
        else:
            sub_chunks = _chunk_paragraphs_by_words(
                seg_text, target_words=380, max_words=450, overlap_words=60
            )

        for sub_text in sub_chunks:
            enriched = format_chunk_with_metadata(
                title=title,
                version=version,
                product_line=product_line,
                status=status,
                page_or_slide=seg_num,
                section_tag=tag,
                text=sub_text,
            )
            raw_records.append(
                {
                    "page_or_slide": seg_num,
                    "section_tag": tag,
                    "allowed_roles": chunk_roles,
                    "content": enriched,
                }
            )

    vectors = embed_documents([c["content"] for c in raw_records], batch_size=25)
    for rec, vec in zip(raw_records, vectors):
        rec["embedding"] = vec
    del vectors
    gc.collect()
    return raw_records, has_restricted


def _ocr_pdf_page(page) -> str:
    """Invoke Tesseract OCR only when PyMuPDF extracts fewer than 30 characters."""
    try:
        import pytesseract
        from PIL import Image

        pix = page.get_pixmap(dpi=180)
        img_bytes = pix.tobytes("png")
        with Image.open(io.BytesIO(img_bytes)) as img:
            text = pytesseract.image_to_string(img)
        del pix, img_bytes
        return text.strip()
    except Exception:
        return ""


def _extract_pdf_docling(raw_bytes: bytes) -> list[dict[str, Any]]:
    """Lazy-load Docling ONLY when Complex Table / Layout Mode is explicitly toggled."""
    from docling.datamodel.base_models import DocumentStream
    from docling.document_converter import DocumentConverter

    stream = DocumentStream(name="uploaded.pdf", stream=io.BytesIO(raw_bytes))
    converter = DocumentConverter()
    result = converter.convert(stream)
    md = result.document.export_to_markdown()
    del converter, result, stream
    gc.collect()

    sections = _chunk_text(md, max_chars=1200, overlap=150)
    return [
        {"page_or_slide": idx, "text": sec}
        for idx, sec in enumerate(sections, start=1)
    ]


def extract_segments(
    file_bytes: bytes,
    file_ext: str,
    use_docling: bool = False,
) -> list[dict[str, Any]]:
    """Extract page/slide/section segments strictly from in-memory bytes."""
    ext = file_ext.lower().lstrip(".")
    segments: list[dict[str, Any]] = []

    if ext == "pdf":
        if use_docling:
            try:
                return _extract_pdf_docling(file_bytes)
            except Exception:
                # Gracefully fall back to PyMuPDF if Docling is not installed
                pass

        import pymupdf as fitz

        doc = fitz.open(stream=file_bytes, filetype="pdf")
        try:
            for idx in range(len(doc)):
                page = doc[idx]
                text = (page.get_text("text") or "").strip()
                if len(text) < 30:
                    ocr_text = _ocr_pdf_page(page)
                    if len(ocr_text) > len(text):
                        text = ocr_text
                if text:
                    segments.append({"page_or_slide": idx + 1, "text": text})
        finally:
            doc.close()
            gc.collect()
        return segments

    if ext == "pptx":
        from pptx import Presentation

        prs = Presentation(io.BytesIO(file_bytes))
        for idx, slide in enumerate(prs.slides, start=1):
            parts: list[str] = []
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    parts.append(shape.text_frame.text.strip())
                elif shape.has_table:
                    for row in shape.table.rows:
                        row_vals = [c.text.strip() for c in row.cells if c.text.strip()]
                        if row_vals:
                            parts.append(" | ".join(row_vals))
            try:
                if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                    notes = slide.notes_slide.notes_text_frame.text.strip()
                    if notes:
                        parts.append(f"[Speaker Notes] {notes}")
            except Exception:
                pass
            full = "\n".join(parts).strip()
            if full:
                segments.append({"page_or_slide": idx, "text": full})
        del prs
        gc.collect()
        return segments

    if ext == "docx":
        from docx import Document

        doc = Document(io.BytesIO(file_bytes))
        blocks: list[str] = []
        for p in doc.paragraphs:
            if p.text and p.text.strip():
                blocks.append(p.text.strip())
        for table in doc.tables:
            for row in table.rows:
                vals = [c.text.strip() for c in row.cells if c.text.strip()]
                if vals:
                    blocks.append(" | ".join(vals))

        # Group into ~1000-char logical sections while preserving tag boundaries
        current: list[str] = []
        current_len = 0
        section_num = 1
        for blk in blocks:
            if current and (current_len + len(blk) > 1000 or detect_section_tag(blk) != "GENERAL"):
                segments.append({"page_or_slide": section_num, "text": "\n".join(current)})
                section_num += 1
                current = [blk]
                current_len = len(blk)
            else:
                current.append(blk)
                current_len += len(blk)
        if current:
            segments.append({"page_or_slide": section_num, "text": "\n".join(current)})
        del doc
        gc.collect()
        return segments

    if ext in ("xlsx", "xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        try:
            for idx, sheet_name in enumerate(wb.sheetnames, start=1):
                ws = wb[sheet_name]
                rows_text: list[str] = [f"Sheet: {sheet_name}"]
                for row in ws.iter_rows(values_only=True):
                    vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if vals:
                        rows_text.append(" | ".join(vals))
                if len(rows_text) > 1:
                    segments.append({"page_or_slide": idx, "text": "\n".join(rows_text)})
        finally:
            wb.close()
            gc.collect()
        return segments

    if ext in ("txt", "md", "csv"):
        text = file_bytes.decode("utf-8", errors="ignore")
        for idx, ch in enumerate(_chunk_text(text), start=1):
            segments.append({"page_or_slide": idx, "text": ch})
        return segments

    raise ValueError(f"Unsupported file extension: .{ext}")


def ingest_document_bytes(
    *,
    file_bytes: bytes,
    filename: str,
    title: str,
    doc_type: str,
    product_line: str,
    version: str,
    status: str,
    owner_name: str,
    allowed_roles: list[str],
    source_system: str = "Bloomfire",
    use_docling: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Upload file bytes to Supabase Storage, extract & chunk, embed in batches of 25, and persist."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "pdf"
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename).strip("_") or f"document.{ext}"
    storage_path = f"knowledge/{uuid.uuid4().hex[:8]}_{safe_name}"
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

    upload_bytes(storage_path, file_bytes, content_type=content_type)

    segments = extract_segments(file_bytes, ext, use_docling=use_docling)
    if not segments:
        raise ValueError(f"No readable text extracted from {filename}.")

    chunk_records, has_restricted = build_enriched_chunks(
        segments=segments,
        file_ext=ext,
        title=title,
        version=version,
        product_line=product_line,
        status=status,
        allowed_roles=allowed_roles,
    )

    doc_row = insert_document(
        {
            "title": title,
            "doc_type": doc_type,
            "product_line": product_line,
            "version": version,
            "status": status,
            "source_system": source_system,
            "storage_path": storage_path,
            "file_ext": ext,
            "owner_name": owner_name,
            "allowed_roles": allowed_roles,
            "has_restricted_tags": has_restricted,
        }
    )

    chunk_payloads = [
        {
            "document_id": doc_row["id"],
            "page_or_slide": rec["page_or_slide"],
            "section_tag": rec["section_tag"],
            "allowed_roles": rec["allowed_roles"],
            "content": rec["content"],
            "embedding": rec["embedding"],
        }
        for rec in chunk_records
    ]

    insert_chunks_batch(chunk_payloads, batch_size=25)
    del chunk_records
    gc.collect()

    return doc_row, chunk_payloads
