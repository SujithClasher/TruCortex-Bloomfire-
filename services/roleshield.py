"""RoleShield: tag parser and live in-memory (BytesIO) PPTX, PDF, DOCX, and XLSX viewers."""

from __future__ import annotations

import io
import re
from typing import Any

ALL_ROLES = ["Operations", "Product", "Technical", "Analytics", "Sales", "Admin"]

TAG_ROLE_MAP: dict[str, list[str]] = {
    "GENERAL": ["Operations", "Product", "Technical", "Analytics", "Sales", "Admin"],
    "INTERNAL_ALGO": ["Product", "Technical", "Analytics", "Admin"],
    "BACKEND_API": ["Technical", "Admin"],
    "TECH_ONLY": ["Technical", "Admin"],
}

TAG_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\[INTERNAL_ALGO\]", re.IGNORECASE), "INTERNAL_ALGO"),
    (re.compile(r"\[BACKEND_API\]", re.IGNORECASE), "BACKEND_API"),
    (re.compile(r"\[TECH[-_]ONLY\]", re.IGNORECASE), "TECH_ONLY"),
]


def detect_section_tag(text: str) -> str:
    """Detect the strictest RoleShield tag present in a slide, page, or section."""
    if not text:
        return "GENERAL"
    # Skip cover-page/TOC legend lines mentioning [GENERAL]/(GENERAL) alongside restricted tags
    filtered_lines = [
        ln
        for ln in text.splitlines()
        if not (
            re.search(r"[\[(]GENERAL[\])]", ln, re.IGNORECASE)
            and any(p.search(ln) for p, _ in TAG_PATTERNS)
        )
    ]
    scan_text = "\n".join(filtered_lines)
    if not scan_text.strip():
        return "GENERAL"
    found: list[str] = []
    for pattern, tag in TAG_PATTERNS:
        if pattern.search(scan_text):
            found.append(tag)
    if not found:
        return "GENERAL"
    for priority_tag in ("BACKEND_API", "TECH_ONLY", "INTERNAL_ALGO"):
        if priority_tag in found:
            return priority_tag
    return found[0]


def allowed_roles_for_tag(tag: str, doc_allowed_roles: list[str] | None = None) -> list[str]:
    """Compute permitted roles for a section tag, intersected with document-level roles."""
    tag_roles = TAG_ROLE_MAP.get(tag, TAG_ROLE_MAP["GENERAL"])
    if not doc_allowed_roles:
        return list(tag_roles)
    allowed = [r for r in tag_roles if r in doc_allowed_roles or r == "Admin"]
    return allowed or ["Admin"]


def is_role_allowed(tag: str, role: str) -> bool:
    """Return True if the given role may view content with this section_tag."""
    if role == "Admin":
        return True
    return role in TAG_ROLE_MAP.get(tag, TAG_ROLE_MAP["GENERAL"])


def inspect_pptx_slides(pptx_bytes: io.BytesIO, active_role: str) -> list[dict[str, Any]]:
    """Inspect slides of a single master PPTX in memory for both grid and live slide viewer."""
    from pptx import Presentation

    pptx_bytes.seek(0)
    prs = Presentation(pptx_bytes)
    slides_info: list[dict[str, Any]] = []

    for idx, slide in enumerate(prs.slides, start=1):
        texts: list[str] = []
        body_lines: list[str] = []
        tables: list[list[list[str]]] = []
        title_text = ""

        if slide.shapes.title and slide.shapes.title.text:
            title_text = slide.shapes.title.text.strip()

        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t:
                    texts.append(t)
                    if not (title_text and t == title_text):
                        for line in t.splitlines():
                            cleaned_line = line.strip()
                            if cleaned_line:
                                body_lines.append(cleaned_line)
            elif shape.has_table:
                tbl_rows: list[list[str]] = []
                for row in shape.table.rows:
                    row_vals = [c.text.strip() for c in row.cells]
                    tbl_rows.append(row_vals)
                    joined = " | ".join(v for v in row_vals if v)
                    if joined:
                        texts.append(joined)
                if tbl_rows:
                    tables.append(tbl_rows)

        notes_text = ""
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                notes_text = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            pass

        full_text = "\n".join(texts + ([notes_text] if notes_text else []))
        tag = detect_section_tag(full_text)
        allowed = is_role_allowed(tag, active_role)

        if not title_text and texts:
            title_text = texts[0].splitlines()[0][:80]
            if body_lines and body_lines[0] == title_text:
                body_lines = body_lines[1:]
        if not title_text:
            title_text = f"Slide {idx}"

        body_preview = " ".join(body_lines) if body_lines else " ".join(texts)
        body_preview = re.sub(r"\s+", " ", body_preview).strip()[:150]

        slides_info.append(
            {
                "slide_num": idx,
                "title": title_text,
                "preview": body_preview if allowed else "Restricted by RoleShield policy for your role.",
                "body_lines": body_lines if allowed else [],
                "tables": tables if allowed else [],
                "notes": notes_text if allowed else "",
                "section_tag": tag,
                "allowed": allowed,
                "allowed_roles": allowed_roles_for_tag(tag),
            }
        )

    return slides_info


def build_role_safe_pptx(pptx_bytes: io.BytesIO, active_role: str) -> tuple[io.BytesIO, list[int]]:
    """Strip restricted slides from the master PPTX strictly in io.BytesIO (zero disk writes)."""
    from pptx import Presentation

    pptx_bytes.seek(0)
    prs = Presentation(pptx_bytes)

    hidden_slides: list[int] = []
    sld_id_lst = prs.slides._sldIdLst
    remove_indices: list[int] = []

    for idx, slide in enumerate(prs.slides):
        texts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text:
                texts.append(shape.text_frame.text)
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                texts.append(slide.notes_slide.notes_text_frame.text)
        except Exception:
            pass

        tag = detect_section_tag("\n".join(texts))
        if not is_role_allowed(tag, active_role):
            remove_indices.append(idx)
            hidden_slides.append(idx + 1)

    for idx in reversed(remove_indices):
        r_id = sld_id_lst[idx].rId
        prs.part.drop_rel(r_id)
        del sld_id_lst[idx]

    out = io.BytesIO()
    prs.save(out)
    out.seek(0)
    return out, hidden_slides


def inspect_pdf_pages(pdf_bytes: io.BytesIO, active_role: str) -> list[dict[str, Any]]:
    """Inspect pages of a master PDF in memory and evaluate RoleShield access per page."""
    import pymupdf as fitz

    pdf_bytes.seek(0)
    doc = fitz.open(stream=pdf_bytes.read(), filetype="pdf")
    pages: list[dict[str, Any]] = []
    try:
        for idx in range(len(doc)):
            text = (doc[idx].get_text("text") or "").strip()
            tag = detect_section_tag(text)
            allowed = is_role_allowed(tag, active_role)
            pages.append(
                {
                    "page_num": idx + 1,
                    "section_tag": tag,
                    "allowed": allowed,
                    "allowed_roles": allowed_roles_for_tag(tag),
                    "text": text if allowed else "",
                }
            )
    finally:
        doc.close()
    return pages


def render_pdf_page_png(
    pdf_bytes: io.BytesIO,
    page_num: int,
    active_role: str,
    dpi: int = 145,
) -> tuple[bytes | None, dict[str, Any]]:
    """Render a single authorized PDF page to PNG bytes in memory (never renders restricted pages)."""
    import pymupdf as fitz

    pdf_bytes.seek(0)
    doc = fitz.open(stream=pdf_bytes.read(), filetype="pdf")
    try:
        idx = max(0, min(len(doc) - 1, page_num - 1))
        page = doc[idx]
        text = (page.get_text("text") or "").strip()
        tag = detect_section_tag(text)
        allowed = is_role_allowed(tag, active_role)
        meta = {
            "page_num": idx + 1,
            "total_pages": len(doc),
            "section_tag": tag,
            "allowed": allowed,
            "allowed_roles": allowed_roles_for_tag(tag),
            "text": text if allowed else "",
        }
        if not allowed:
            return None, meta
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        png_bytes = pix.tobytes("png")
        del pix
        return png_bytes, meta
    finally:
        doc.close()


def build_role_safe_pdf(pdf_bytes: io.BytesIO, active_role: str) -> tuple[io.BytesIO, list[int]]:
    """Strip restricted pages from a master PDF strictly in io.BytesIO."""
    import pymupdf as fitz

    pdf_bytes.seek(0)
    doc = fitz.open(stream=pdf_bytes.read(), filetype="pdf")
    hidden_pages: list[int] = []
    try:
        keep_pages: list[int] = []
        for idx in range(len(doc)):
            text = doc[idx].get_text("text") or ""
            tag = detect_section_tag(text)
            if is_role_allowed(tag, active_role):
                keep_pages.append(idx)
            else:
                hidden_pages.append(idx + 1)

        out_doc = fitz.open()
        for p in keep_pages:
            out_doc.insert_pdf(doc, from_page=p, to_page=p)
        out = io.BytesIO(out_doc.tobytes())
        out_doc.close()
        out.seek(0)
        return out, hidden_pages
    finally:
        doc.close()


def inspect_docx_blocks(docx_bytes: io.BytesIO, active_role: str) -> list[dict[str, Any]]:
    """Parse a DOCX in exact body order into formatted blocks with live RoleShield gating."""
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    docx_bytes.seek(0)
    doc = Document(docx_bytes)
    blocks: list[dict[str, Any]] = []
    current_tag = "GENERAL"

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            text = (p.text or "").strip()
            if not text:
                continue
            style_name = (p.style.name or "").lower() if p.style else ""
            is_heading = style_name.startswith("heading") or style_name == "title"
            detected = detect_section_tag(text)
            if detected != "GENERAL":
                current_tag = detected
            elif is_heading or re.search(r"\[GENERAL\]", text, re.IGNORECASE):
                current_tag = "GENERAL"

            tag_to_check = detected if detected != "GENERAL" else current_tag
            allowed = is_role_allowed(tag_to_check, active_role)
            kind = (
                "h1"
                if ("title" in style_name or "heading 1" in style_name)
                else ("h2" if "heading" in style_name else "p")
            )
            blocks.append(
                {
                    "kind": kind,
                    "text": text if allowed else "",
                    "section_tag": tag_to_check,
                    "allowed": allowed,
                    "allowed_roles": allowed_roles_for_tag(tag_to_check),
                }
            )
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows: list[list[str]] = []
            flat_texts: list[str] = []
            for row in tbl.rows:
                vals = [c.text.strip() for c in row.cells]
                rows.append(vals)
                flat_texts.extend(vals)
            detected = detect_section_tag(" ".join(flat_texts))
            tag_to_check = detected if detected != "GENERAL" else current_tag
            allowed = is_role_allowed(tag_to_check, active_role)
            blocks.append(
                {
                    "kind": "table",
                    "rows": rows if allowed else [],
                    "section_tag": tag_to_check,
                    "allowed": allowed,
                    "allowed_roles": allowed_roles_for_tag(tag_to_check),
                }
            )
    return blocks


def inspect_xlsx_sheets(xlsx_bytes: io.BytesIO) -> dict[str, list[list[str]]]:
    """Parse an Excel workbook from BytesIO into {sheet_name: rows}."""
    import openpyxl

    xlsx_bytes.seek(0)
    wb = openpyxl.load_workbook(xlsx_bytes, read_only=True, data_only=True)
    sheets: dict[str, list[list[str]]] = {}
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) if v is not None else "" for v in row]
                if any(v.strip() for v in vals):
                    rows.append(vals)
            sheets[name] = rows
    finally:
        wb.close()
    return sheets


MIME_TYPES: dict[str, str] = {
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
}


def inspect_text_blocks(text_bytes: io.BytesIO, active_role: str) -> list[dict[str, Any]]:
    """Inspect TXT/MD/CSV sections in memory with RoleShield gating per block/section."""
    text_bytes.seek(0)
    raw = text_bytes.read().decode("utf-8", errors="ignore")
    blocks: list[dict[str, Any]] = []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", raw) if p.strip()]
    current_tag = "GENERAL"
    for idx, para in enumerate(paragraphs, start=1):
        detected = detect_section_tag(para)
        if detected != "GENERAL":
            current_tag = detected
        elif para.startswith("#"):
            current_tag = "GENERAL"
        tag = detected if detected != "GENERAL" else current_tag
        allowed = is_role_allowed(tag, active_role)
        blocks.append(
            {
                "section_num": idx,
                "section_tag": tag,
                "allowed": allowed,
                "allowed_roles": allowed_roles_for_tag(tag),
                "text": para if allowed else "",
            }
        )
    return blocks


def build_role_safe_text(text_bytes: io.BytesIO, active_role: str) -> tuple[io.BytesIO, list[int]]:
    """Strip restricted paragraphs/sections from TXT/MD/CSV in io.BytesIO."""
    blocks = inspect_text_blocks(text_bytes, active_role)
    hidden = [b["section_num"] for b in blocks if not b["allowed"]]
    kept = [b["text"] for b in blocks if b["allowed"]]
    out = io.BytesIO("\n\n".join(kept).encode("utf-8"))
    out.seek(0)
    return out, hidden


def build_role_safe_docx(docx_bytes: io.BytesIO, active_role: str) -> tuple[io.BytesIO, list[str]]:
    """Strip restricted paragraphs and tables from a master DOCX strictly in io.BytesIO."""
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    docx_bytes.seek(0)
    doc = Document(docx_bytes)
    current_tag = "GENERAL"
    hidden_sections: list[str] = []
    to_remove: list[Any] = []

    for child in list(doc.element.body.iterchildren()):
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            text = (p.text or "").strip()
            if not text:
                if not is_role_allowed(current_tag, active_role):
                    to_remove.append(child)
                continue
            style_name = (p.style.name or "").lower() if p.style else ""
            is_heading = style_name.startswith("heading") or style_name == "title"
            detected = detect_section_tag(text)
            if detected != "GENERAL":
                current_tag = detected
            elif is_heading or re.search(r"\[GENERAL\]", text, re.IGNORECASE):
                current_tag = "GENERAL"
            tag_to_check = detected if detected != "GENERAL" else current_tag
            if not is_role_allowed(tag_to_check, active_role):
                to_remove.append(child)
                hidden_sections.append(text[:80])
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            flat_texts: list[str] = []
            for row in tbl.rows:
                flat_texts.extend(c.text.strip() for c in row.cells)
            detected = detect_section_tag(" ".join(flat_texts))
            tag_to_check = detected if detected != "GENERAL" else current_tag
            if not is_role_allowed(tag_to_check, active_role):
                to_remove.append(child)
                hidden_sections.append(f"Table [{tag_to_check}]")

    for el in to_remove:
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)

    out = io.BytesIO()
    doc.save(out)
    out.seek(0)
    return out, hidden_sections


def safe_download_filename(doc_title: str, active_role: str, file_ext: str) -> str:
    """Return `<DocTitle>_<Role>_Safe.<ext>` cleanly sanitized for browser downloads."""
    clean_title = re.sub(r"[^A-Za-z0-9._-]+", "_", (doc_title or "Document").strip()).strip("_")
    clean_role = re.sub(r"[^A-Za-z0-9]+", "_", (active_role or "User").strip()).strip("_")
    ext = (file_ext or "bin").lower().lstrip(".")
    return f"{clean_title}_{clean_role}_Safe.{ext}"


def build_role_safe_file(
    raw_bytes: io.BytesIO,
    file_ext: str,
    active_role: str,
) -> tuple[io.BytesIO, list[Any], str]:
    """Return `(safe_bytes_io, hidden_items, mime_type)` strictly in memory for any supported doc."""
    ext = (file_ext or "").lower().lstrip(".")
    mime = MIME_TYPES.get(ext, "application/octet-stream")
    if ext == "pptx":
        safe_io, hidden = build_role_safe_pptx(raw_bytes, active_role)
        return safe_io, hidden, mime
    if ext == "pdf":
        safe_io, hidden = build_role_safe_pdf(raw_bytes, active_role)
        return safe_io, hidden, mime
    if ext == "docx":
        safe_io, hidden = build_role_safe_docx(raw_bytes, active_role)
        return safe_io, hidden, mime
    if ext in ("txt", "md", "csv"):
        safe_io, hidden = build_role_safe_text(raw_bytes, active_role)
        return safe_io, hidden, mime

    raw_bytes.seek(0)
    copy_io = io.BytesIO(raw_bytes.read())
    copy_io.seek(0)
    return copy_io, [], mime
