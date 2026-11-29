"""View 3: RoleShield Vault — Live PPTX, PDF, DOCX & XLSX Document Viewer (1 Master File)."""

from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from services.roleshield import (
    build_role_safe_docx,
    build_role_safe_pdf,
    build_role_safe_pptx,
    build_role_safe_text,
    inspect_docx_blocks,
    inspect_pdf_pages,
    inspect_pptx_slides,
    inspect_text_blocks,
    inspect_xlsx_sheets,
    render_pdf_page_png,
    safe_download_filename,
)
from services.supabase_client import (
    download_bytes,
    fetch_documents,
    insert_audit_log,
)
from ui.icons import svg_icon
from ui.styles import rerun_fragment


def _render_locked_canvas(unit_label: str, tag: str, allowed_roles: list[str], active_role: str) -> None:
    """Render a full live RoleShield lock canvas when a slide/page/section is restricted."""
    st.markdown(
        f"""
        <div style="background:#FEF2F2; border:2px dashed #DC2626; border-radius:16px; padding:48px 32px; text-align:center; margin:8px 0 14px 0;">
            <div style="margin-bottom:10px;">{svg_icon('lock', 34, '#DC2626')}</div>
            <span class="tc-pill tc-pill-red">Hidden Live · [{html.escape(tag)}]</span>
            <h3 style="margin:10px 0 6px 0; color:#991B1B;">{html.escape(unit_label)} Restricted by RoleShield</h3>
            <p style="margin:0 auto; max-width:520px; color:#7F1D1D; font-size:0.94rem;">
                Your active role (<strong>{html.escape(active_role)}</strong>) cannot view this content.
                Permitted roles: <strong>{html.escape(', '.join(allowed_roles))}</strong>.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_pptx_live_viewer(doc: dict, active_role: str, user_email: str) -> None:
    """Render an interactive 16:9 PowerPoint Slide Viewer + Slide Thumbnail Strip."""
    with st.spinner("Loading single master presentation..."):
        master_buf = download_bytes(doc["storage_path"])
        slides_info = inspect_pptx_slides(master_buf, active_role)
        safe_pptx_buf, hidden_slides = build_role_safe_pptx(master_buf, active_role)

    total_slides = len(slides_info)
    visible_count = total_slides - len(hidden_slides)

    # Metrics + Safe Download Row
    m1, m2, m3, m4 = st.columns([1, 1, 1, 1.6], gap="small")
    with m1:
        with st.container(border=True):
            st.metric("Total Slides", total_slides)
    with m2:
        with st.container(border=True):
            st.metric(f"Visible ({active_role})", visible_count)
    with m3:
        with st.container(border=True):
            st.metric("Hidden Live", len(hidden_slides))
    with m4:
        st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
        clicked = st.download_button(
            label="Download Role-Safe Deck (.pptx)",
            icon=":material/download:",
            data=safe_pptx_buf.getvalue(),
            file_name=f"{doc['title'].replace(' ', '_')}_{active_role}_SAFE.pptx",
            mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            type="primary",
            width="stretch",
        )
        if clicked:
            insert_audit_log(
                user_email=user_email,
                user_role=active_role,
                action_type="ROLESHIELD_EXPORT",
                masked_input=doc["title"],
                details=f"Downloaded role-safe PPTX; stripped slides: {hidden_slides}",
            )
        st.caption(
            f"Role-safe deck: **{visible_count}** of **{total_slides}** slides included"
            f" · **{len(hidden_slides)}** restricted slide(s) stripped for `{active_role}`."
        )

    if not slides_info:
        st.info("No slides found in this presentation.")
        return

    slide_state_key = f"pptx_slide_idx_{doc['id']}"
    sync_pptx_key = f"sync_pptx_{doc['id']}"
    jump_page = st.session_state.pop("roleshield_selected_page", None)
    if jump_page is not None:
        st.session_state[slide_state_key] = max(1, min(total_slides, int(jump_page)))
        st.session_state[sync_pptx_key] = True
    elif slide_state_key not in st.session_state:
        st.session_state[slide_state_key] = 1
        st.session_state[sync_pptx_key] = True

    cur_slide_num = max(1, min(total_slides, int(st.session_state[slide_state_key])))

    # Navigation Bar
    nav1, nav2, nav3, nav4 = st.columns([1, 2.2, 1, 1.4], vertical_alignment="center")
    sel_key = f"pptx_select_{doc['id']}"
    with nav1:
        if st.button("Prev Slide", icon=":material/chevron_left:", disabled=(cur_slide_num <= 1), width="stretch"):
            st.session_state[slide_state_key] = cur_slide_num - 1
            st.session_state[sync_pptx_key] = True
            rerun_fragment()
    with nav2:
        if st.session_state.pop(sync_pptx_key, False) or sel_key not in st.session_state:
            st.session_state[sel_key] = cur_slide_num
        chosen_slide = st.selectbox(
            "Slide",
            list(range(1, total_slides + 1)),
            format_func=lambda n: (
                f"Slide {n} of {total_slides}: {slides_info[n - 1]['title'][:42]}"
                + (" [Hidden Live]" if not slides_info[n - 1]["allowed"] else "")
            ),
            key=sel_key,
            label_visibility="collapsed",
        )
        if chosen_slide != cur_slide_num:
            st.session_state[slide_state_key] = chosen_slide
            rerun_fragment()
    with nav3:
        if st.button("Next Slide", icon=":material/chevron_right:", disabled=(cur_slide_num >= total_slides), width="stretch"):
            st.session_state[slide_state_key] = cur_slide_num + 1
            st.session_state[sync_pptx_key] = True
            rerun_fragment()
    with nav4:
        view_mode = st.radio(
            "Layout",
            ["Slide Stage", "All Grid"],
            horizontal=True,
            label_visibility="collapsed",
            key=f"pptx_mode_{doc['id']}",
        )

    if view_mode == "Slide Stage":
        s = slides_info[cur_slide_num - 1]
        tag = s["section_tag"]
        if not s["allowed"]:
            _render_locked_canvas(f"Slide {s['slide_num']}", tag, s["allowed_roles"], active_role)
        else:
            tag_pill = (
                f'<span class="tc-pill tc-pill-amber">{html.escape(tag)}</span>'
                if tag != "GENERAL"
                else '<span class="tc-pill tc-pill-teal">GENERAL</span>'
            )
            bullets_html = "".join(
                f"<li style='margin-bottom:10px;'>{html.escape(line.lstrip('•-* ').strip())}</li>"
                for line in s.get("body_lines", [])
            )
            tables_html = ""
            for tbl in s.get("tables", []):
                rows_h = "".join(
                    "<tr>" + "".join(f"<td style='border:1px solid #CBD5E1; padding:6px 10px;'>{html.escape(c)}</td>" for c in r) + "</tr>"
                    for r in tbl
                )
                tables_html += f"<table style='width:100%; border-collapse:collapse; margin-top:14px; font-size:0.9rem;'>{rows_h}</table>"

            st.markdown(
                f"""
                <div style="background:#FFFFFF; border:1px solid #CBD5E1; border-radius:16px; overflow:hidden; box-shadow:0 8px 28px rgba(6,59,92,0.08); margin:8px 0 14px 0;">
                    <div style="height:8px; background:linear-gradient(90deg, #063B5C 0%, #00A6CA 85%, #FCD800 100%);"></div>
                    <div style="padding:28px 38px 34px 38px; min-height:360px; display:flex; flex-direction:column; justify-content:space-between;">
                        <div>
                            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">
                                <span style="font-size:0.78rem; font-weight:700; letter-spacing:0.06em; color:#64748B;">
                                    {html.escape(doc['title'].upper())} · {html.escape(doc['version'])}
                                </span>
                                <div>
                                    {tag_pill}
                                    <span class="tc-pill tc-pill-navy">Slide {s['slide_num']} / {total_slides}</span>
                                </div>
                            </div>
                            <h2 style="color:#063B5C; font-size:1.5rem; font-weight:800; margin:0 0 18px 0; line-height:1.25;">
                                {html.escape(s['title'])}
                            </h2>
                            <ul style="color:#0F2537; font-size:1.03rem; line-height:1.65; padding-left:22px; margin:0;">
                                {bullets_html if bullets_html else f"<li>{html.escape(s['preview'])}</li>"}
                            </ul>
                            {tables_html}
                        </div>
                        <div style="margin-top:26px; padding-top:10px; border-top:1px solid #E2E8F0; display:flex; justify-content:space-between; font-size:0.75rem; color:#64748B;">
                            <span>TransUnion CIBIL · Governed by RoleShield</span>
                            <span>Owner: {html.escape(doc.get('owner_name', ''))}</span>
                        </div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if s.get("notes"):
                with st.expander("Speaker Notes"):
                    st.write(s["notes"])

        # Clickable Slide Strip Thumbnails
        st.markdown("##### Slide Navigator")
        strip_cols = st.columns(4)
        for idx, sl in enumerate(slides_info):
            col = strip_cols[idx % 4]
            sl_num = sl["slide_num"]
            is_active = sl_num == cur_slide_num
            with col:
                prefix = "🔒 " if not sl["allowed"] else ""
                btn_type = "primary" if is_active else "secondary"
                if st.button(
                    f"{prefix}Slide {sl_num}: {sl['title'][:22]}",
                    key=f"thumb_{doc['id']}_{sl_num}",
                    type=btn_type,
                    width="stretch",
                ):
                    st.session_state[slide_state_key] = sl_num
                    st.session_state[sel_key] = sl_num
                    rerun_fragment()
        return

    # Grid Overview Mode (4-column equal-height rows)
    for row_start in range(0, len(slides_info), 4):
        grid_cols = st.columns(4, gap="medium")
        for col_idx, s in enumerate(slides_info[row_start : row_start + 4]):
            col = grid_cols[col_idx]
            tag = s["section_tag"]
            if not s["allowed"]:
                card_cls = "tc-slide-hidden"
                badge = f'<span class="tc-pill tc-pill-red">Hidden Live · RoleShield ([{html.escape(tag)}])</span>'
                body_html = (
                    f"<div style='font-size:0.8rem; margin-top:6px;'>{svg_icon('lock', 13, '#991B1B')}Restricted to "
                    f"{html.escape(', '.join(s['allowed_roles']))}.</div>"
                )
            elif tag != "GENERAL":
                card_cls = "tc-slide-restricted-ok"
                badge = f'<span class="tc-pill tc-pill-amber">Authorized Only · [{html.escape(tag)}]</span>'
                body_html = f"<div style='font-size:0.8rem; color:#475569; margin-top:6px;'>{html.escape(s['preview'])}</div>"
            else:
                card_cls = "tc-slide-general"
                badge = '<span class="tc-pill tc-pill-teal">Allowed</span>'
                body_html = f"<div style='font-size:0.8rem; color:#334155; margin-top:6px;'>{html.escape(s['preview'])}</div>"

            with col:
                st.markdown(
                    f"""
                    <div class="tc-slide-card {card_cls}">
                        <div>
                            <div style="font-size:0.74rem; font-weight:700; opacity:0.8;">SLIDE {s['slide_num']}</div>
                            <div style="font-weight:700; font-size:0.9rem; margin-top:3px; color:#063B5C;">{html.escape(s['title'])}</div>
                            {body_html}
                        </div>
                        <div style="margin-top:10px;">{badge}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


def _render_pdf_live_viewer(doc: dict, active_role: str, user_email: str) -> None:
    """Render a live high-DPI PDF page image viewer in memory with RoleShield gating."""
    with st.spinner("Rendering live PDF document..."):
        master_pdf = download_bytes(doc["storage_path"])
        pages_meta = inspect_pdf_pages(master_pdf, active_role)
        safe_pdf, hidden_pages = build_role_safe_pdf(master_pdf, active_role)

    total_pages = len(pages_meta)
    if total_pages == 0:
        st.info("No readable pages found in this PDF.")
        return

    page_state_key = f"pdf_page_idx_{doc['id']}"
    sync_pdf_key = f"sync_pdf_{doc['id']}"
    jump_page = st.session_state.pop("roleshield_selected_page", None)
    if jump_page is not None:
        st.session_state[page_state_key] = max(1, min(total_pages, int(jump_page)))
        st.session_state[sync_pdf_key] = True
    elif page_state_key not in st.session_state:
        st.session_state[page_state_key] = 1
        st.session_state[sync_pdf_key] = True

    cur_page = max(1, min(total_pages, int(st.session_state[page_state_key])))

    c1, c2, c3, c4 = st.columns([1, 2, 1, 1.8], vertical_alignment="center")
    pdf_sel_key = f"pdf_select_{doc['id']}"
    with c1:
        if st.button("Prev Page", icon=":material/chevron_left:", disabled=(cur_page <= 1), width="stretch"):
            st.session_state[page_state_key] = cur_page - 1
            st.session_state[sync_pdf_key] = True
            rerun_fragment()
    with c2:
        if st.session_state.pop(sync_pdf_key, False) or pdf_sel_key not in st.session_state:
            st.session_state[pdf_sel_key] = cur_page
        chosen_page = st.selectbox(
            "Page",
            list(range(1, total_pages + 1)),
            format_func=lambda p: f"Page {p} of {total_pages}" + (" [Hidden Live]" if not pages_meta[p - 1]["allowed"] else ""),
            key=pdf_sel_key,
            label_visibility="collapsed",
        )
        if chosen_page != cur_page:
            st.session_state[page_state_key] = chosen_page
            rerun_fragment()
    with c3:
        if st.button("Next Page", icon=":material/chevron_right:", disabled=(cur_page >= total_pages), width="stretch"):
            st.session_state[page_state_key] = cur_page + 1
            st.session_state[sync_pdf_key] = True
            rerun_fragment()
    with c4:
        dl_clicked = st.download_button(
            label=f"Download Role-Safe PDF ({active_role})",
            icon=":material/download:",
            data=safe_pdf.getvalue(),
            file_name=f"{doc['title'].replace(' ', '_')}_{active_role}_SAFE.pdf",
            mime="application/pdf",
            type="primary",
            width="stretch",
        )
        if dl_clicked:
            insert_audit_log(
                user_email=user_email,
                user_role=active_role,
                action_type="ROLESHIELD_EXPORT",
                masked_input=doc["title"],
                details=f"Downloaded role-safe PDF; stripped pages: {hidden_pages}",
            )

    if hidden_pages:
        st.warning(f"RoleShield stripped pages {hidden_pages} live in memory for `{active_role}`.")

    png_bytes, meta = render_pdf_page_png(master_pdf, cur_page, active_role, dpi=145)
    if png_bytes is None:
        _render_locked_canvas(f"Page {meta['page_num']}", meta["section_tag"], meta["allowed_roles"], active_role)
        return

    _, page_frame, _ = st.columns([0.1, 0.8, 0.1])
    with page_frame:
        with st.container(border=True):
            st.image(png_bytes, width="stretch")
        if meta.get("text"):
            with st.expander(f"View extracted text (Page {cur_page})"):
                st.write(meta["text"])


def _render_docx_live_viewer(doc: dict, active_role: str, user_email: str) -> None:
    """Render a live Word Document (DOCX) canvas with formatted headings, paragraphs & tables."""
    with st.spinner("Rendering live Word document..."):
        master_docx = download_bytes(doc["storage_path"])
        blocks = inspect_docx_blocks(master_docx, active_role)

    top_l, top_r = st.columns([3.5, 1.5], vertical_alignment="center")
    with top_l:
        st.caption(f"Live Word Document View · Owner: **{doc.get('owner_name', '')}**")
    with top_r:
        has_restricted = any(not b["allowed"] for b in blocks)
        if not has_restricted:
            clicked = st.download_button(
                label="Download DOCX",
                icon=":material/download:",
                data=master_docx.getvalue(),
                file_name=f"{doc['title'].replace(' ', '_')}_{doc['version']}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                type="primary",
                width="stretch",
            )
            if clicked:
                insert_audit_log(
                    user_email=user_email,
                    user_role=active_role,
                    action_type="ROLESHIELD_EXPORT",
                    masked_input=doc["title"],
                    details="Downloaded authorized DOCX",
                )

    if not blocks:
        st.info("No readable content in this document.")
        return

    html_parts: list[str] = []
    for blk in blocks:
        if not blk["allowed"]:
            html_parts.append(
                f"<div style='background:#FEF2F2; border:1px dashed #DC2626; border-radius:10px; padding:12px 16px; margin:12px 0; color:#991B1B;'>"
                f"{svg_icon('lock', 14, '#991B1B')}<strong>Hidden Live ([{html.escape(blk['section_tag'])}])</strong> — Restricted for {html.escape(active_role)}."
                f"</div>"
            )
            continue

        kind = blk["kind"]
        if kind == "h1":
            html_parts.append(
                f"<h2 style='color:#063B5C; border-bottom:2px solid #E2E8F0; padding-bottom:8px; margin:4px 0 14px 0;'>{html.escape(blk['text'])}</h2>"
            )
        elif kind == "h2":
            html_parts.append(
                f"<h4 style='color:#007A8C; margin:16px 0 6px 0;'>{html.escape(blk['text'])}</h4>"
            )
        elif kind == "table":
            rows_h = "".join(
                "<tr>" + "".join(f"<td style='border:1px solid #CBD5E1; padding:7px 10px;'>{html.escape(c)}</td>" for c in r) + "</tr>"
                for r in blk.get("rows", [])
            )
            html_parts.append(f"<table style='width:100%; border-collapse:collapse; margin:12px 0; font-size:0.9rem;'>{rows_h}</table>")
        else:
            html_parts.append(
                f"<p style='color:#0F2537; line-height:1.68; margin:0 0 12px 0; font-size:0.96rem;'>{html.escape(blk['text'])}</p>"
            )

    _, paper_col, _ = st.columns([0.08, 0.84, 0.08])
    with paper_col:
        master_docx_dl = download_bytes(doc["storage_path"])
        safe_docx, hidden_secs = build_role_safe_docx(master_docx_dl, active_role)
        dl_col, info_col = st.columns([1.4, 2.6], vertical_alignment="center")
        with dl_col:
            if st.download_button(
                label=f"Download Role-Safe DOCX ({active_role})",
                icon=":material/download:",
                data=safe_docx.getvalue(),
                file_name=safe_download_filename(doc["title"], active_role, "docx"),
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                type="primary",
                width="stretch",
            ):
                insert_audit_log(
                    user_email=user_email,
                    user_role=active_role,
                    action_type="ROLESHIELD_EXPORT",
                    masked_input=doc["title"],
                    details=f"Downloaded role-safe DOCX; stripped sections: {hidden_secs}",
                )
        with info_col:
            st.caption(f"RoleShield stripped {len(hidden_secs)} restricted section(s) for `{active_role}`.")
        st.markdown(
            f"""
            <div style="background:#FFFFFF; border:1px solid #CBD5E1; border-radius:14px; padding:32px 40px; box-shadow:0 6px 22px rgba(6,59,92,0.06); margin:8px 0;">
                {''.join(html_parts)}
            </div>
            """,
            unsafe_allow_html=True,
        )


def _render_text_live_viewer(doc: dict, active_role: str, user_email: str) -> None:
    """Render TXT/MD/CSV documents with per-section RoleShield gating and safe export."""
    ext = (doc.get("file_ext") or "txt").lower().lstrip(".")
    master_txt = download_bytes(doc["storage_path"])
    blocks = inspect_text_blocks(master_txt, active_role)
    safe_txt, hidden_secs = build_role_safe_text(master_txt, active_role)
    if st.download_button(
        label=f"Download Role-Safe .{ext.upper()} ({active_role})",
        icon=":material/download:",
        data=safe_txt.getvalue(),
        file_name=safe_download_filename(doc["title"], active_role, ext),
        mime="text/plain",
        type="primary",
        width="content",
    ):
        insert_audit_log(
            user_email=user_email,
            user_role=active_role,
            action_type="ROLESHIELD_EXPORT",
            masked_input=doc["title"],
            details=f"Downloaded role-safe {ext.upper()}; stripped sections: {hidden_secs}",
        )
    if not blocks:
        st.info("No readable text sections found.")
        return
    for blk in blocks:
        if not blk["allowed"]:
            st.markdown(
                f"<div class='tc-slide-card tc-slide-hidden'>"
                f"{svg_icon('lock', 14, '#991B1B')}<strong>Section {blk['section_num']} Hidden Live ([{html.escape(blk['section_tag'])}])</strong>"
                f"</div>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(blk["text"])


def _render_xlsx_live_viewer(doc: dict) -> None:
    """Render an Excel workbook live with sheet tabs."""
    with st.spinner("Loading live Excel workbook..."):
        master_xlsx = download_bytes(doc["storage_path"])
        sheets = inspect_xlsx_sheets(master_xlsx)

    if not sheets:
        st.info("No readable sheets found.")
        return

    sheet_name = st.selectbox("Select Worksheet", list(sheets.keys()))
    rows = sheets[sheet_name]
    if len(rows) > 1:
        df = pd.DataFrame(rows[1:], columns=rows[0])
    else:
        df = pd.DataFrame(rows)
    st.dataframe(df, width="stretch", hide_index=True)


@st.fragment
def _render_roleshield_fragment(active_role: str, user_email: str) -> None:
    """Isolated RoleShield Vault fragment for zero-flicker slide & page navigation."""
    st.markdown("### RoleShield Vault — Live Document Viewer")
    st.caption(
        "Streams one single master file and enforces live RoleShield slide/page/section locks per logged-in role—zero duplicate copies saved."
    )

    docs = fetch_documents(role_filter=active_role)
    if not docs:
        st.info(
            f"No uploaded documents are available for `{active_role}` yet. "
            "Upload PDF, PPTX, DOCX, XLSX, or TXT files in **Governance & Audit**."
        )
        return

    docs_sorted = sorted(
        docs,
        key=lambda d: (0 if d.get("file_ext") == "pptx" else 1, d.get("title", "")),
    )
    preselect_id = st.session_state.pop("roleshield_selected_doc_id", None)
    doc_ids = [d["id"] for d in docs_sorted]
    doc_by_id = {d["id"]: d for d in docs_sorted}
    label_map = {
        d["id"]: (
            f"{d['title']} ({d['version']}) · .{d['file_ext'].upper()}"
            + (" [RoleShield Tagged]" if d.get("has_restricted_tags") else "")
        )
        for d in docs_sorted
    }
    default_idx = doc_ids.index(preselect_id) if preselect_id in doc_by_id else 0
    selected_id = st.selectbox(
        "Select Master Document from Bloomfire Vault",
        doc_ids,
        index=default_idx,
        format_func=lambda did: label_map.get(did, str(did)),
        key="roleshield_master_doc_select",
    )
    doc = doc_by_id[selected_id]

    st.markdown(
        f"""
        <div class="tc-vault-banner">
            <div>
                <div style="font-size:0.72rem; letter-spacing:0.08em; color:#7DD3FC; font-weight:700; text-transform:uppercase;">
                    RoleShield Master Vault
                </div>
                <div style="font-size:1.06rem; font-weight:700; margin-top:2px;">
                    1 Approved Master File · Zero Duplicate Copies
                </div>
            </div>
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                <span class="tc-pill tc-pill-teal">Active Role: {html.escape(active_role)}</span>
                <span class="tc-pill tc-pill-navy">.{html.escape(str(doc.get('file_ext', '')).upper())}</span>
                <span class="tc-pill tc-pill-green">{html.escape(str(doc.get('status', 'Approved')))}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    ext = (doc.get("file_ext") or "").lower()
    if ext == "pptx":
        _render_pptx_live_viewer(doc, active_role, user_email)
    elif ext == "pdf":
        _render_pdf_live_viewer(doc, active_role, user_email)
    elif ext == "docx":
        _render_docx_live_viewer(doc, active_role, user_email)
    elif ext in ("xlsx", "xlsm"):
        _render_xlsx_live_viewer(doc)
    elif ext in ("txt", "md", "csv"):
        _render_text_live_viewer(doc, active_role, user_email)
    else:
        st.info(f"Live preview for .{ext} is not available.")


def render_roleshield_tab(active_role: str, user_email: str) -> None:
    """Render View 3: RoleShield Vault — Live PPTX, PDF, DOCX & XLSX Viewer."""
    _render_roleshield_fragment(active_role, user_email)
