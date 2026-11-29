"""View 4: SchemaLens — Data Map, Join Check, Plain English -> Safe SQL & Legacy Script Audit."""

from __future__ import annotations

import html

import streamlit as st

from services import ai_client, guardllm, schemalens
from services.supabase_client import fetch_schema_dictionaries
from ui.icons import svg_icon
from ui.styles import render_shimmer_skeleton_html

def _build_dynamic_samples(metadata: dict) -> tuple[str, str, str]:
    """Generate dynamic NL prompts and a starter audit SQL from the uploaded dictionary tables."""
    tables = metadata.get("tables") or {}
    t_names = list(tables.keys())
    if not t_names:
        return (
            "Summarize key metrics grouped by category",
            "Count child records joined safely to parent records",
            "-- Paste a SQL script to audit against your uploaded Data Dictionary\nSELECT * FROM TABLE_NAME;",
        )
    t1 = t_names[0]
    t1_cols = [c.get("column_name", "id") for c in (tables.get(t1) or []) if c.get("column_name")]
    dim_col = next((c for c in t1_cols if not c.endswith("_id")), t1_cols[0] if t1_cols else "id")
    if len(t_names) >= 2:
        t2 = t_names[1]
        t2_cols = [c.get("column_name", "id") for c in (tables.get(t2) or []) if c.get("column_name")]
        pk1 = next((c.get("column_name") for c in tables[t1] if c.get("key_type") == "PK"), t1_cols[0] if t1_cols else "id")
        fk2 = next((c.get("column_name") for c in tables[t2] if c.get("key_type") in ("FK", "PK")), pk1)
        metric_col = next((c for c in t2_cols if not c.endswith("_id") and c != fk2), t2_cols[-1] if t2_cols else "val")
        s1 = f"Count {t2} records by {dim_col} from {t1}"
        s2 = f"Summarize {metric_col} in {t2} per {dim_col} using pre-aggregated CTEs"
        legacy_sql = (
            f"-- Legacy script submitted for SchemaLens audit\n"
            f"SELECT a.{dim_col}, COUNT(b.{fk2}) AS row_cnt\n"
            f"FROM {t1} a\n"
            f"JOIN {t2} b ON a.{pk1} = b.{fk2}\n"
            f"GROUP BY a.{dim_col};"
        )
        return s1, s2, legacy_sql

    s1 = f"Count records in {t1} grouped by {dim_col}"
    s2 = f"Summarize {t1} columns by {dim_col}"
    legacy_sql = f"SELECT {dim_col}, COUNT(*) AS cnt FROM {t1} GROUP BY {dim_col};"
    return s1, s2, legacy_sql


def _render_sql_card(title: str, sql_text: str, matches_rules: bool = True) -> None:
    badge = (
        f'<span class="tc-pill tc-pill-green">{svg_icon("check", 12, "#0E6F3C")}Matches Bloomfire Rules</span>'
        if matches_rules
        else '<span class="tc-pill tc-pill-amber">Review Rules</span>'
    )
    st.markdown(
        f"""
        <div class="tc-sql-card" style="margin-bottom:4px; border-bottom-left-radius:6px; border-bottom-right-radius:6px;">
            <div class="tc-sql-card-header" style="margin-bottom:0; padding-bottom:0; border-bottom:none;">
                <div>
                    <strong style="color:#FFFFFF; font-size:0.94rem;">{html.escape(title)}</strong>
                </div>
                <div>
                    {badge}
                    <span class="tc-pill tc-pill-teal">Zero Live DB · Zero PII</span>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.code(sql_text, language="sql")


@st.fragment
def _render_schemalens_fragment(active_role: str, user_email: str, guard_mode: str) -> None:
    """Isolated SchemaLens fragment — SQL generation and audit updates only this panel."""
    st.markdown(
        """
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:6px;">
            <div>
                <h3 style="margin:0;">SchemaLens — Data Map &amp; Safe SQL</h3>
            </div>
            <div>
                <span class="tc-pill tc-pill-teal">Zero Live DB · Zero PII</span>
                <span class="tc-pill tc-pill-navy">Owner-Approved Excel Dictionaries</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    schemas = fetch_schema_dictionaries(role_filter=active_role)
    if not schemas:
        st.markdown(
            f"""
            <div class="tc-card" style="border-left: 5px solid #007A8C; background: #F8FAFC;">
                <span class="tc-pill tc-pill-teal">SchemaLens Ready</span>
                <span class="tc-pill tc-pill-navy">Active Role: {html.escape(active_role)}</span>
                <h4 style="margin: 8px 0 4px 0; color: #063B5C;">No Excel Data Dictionary Available</h4>
                <p style="margin: 0; color: #334155;">
                    Either no Excel Data Dictionaries (<code>.xlsx</code> with <code>Tables_Columns</code> and
                    <code>Relationships</code> sheets) have been uploaded yet, or your active role
                    (<strong>{html.escape(active_role)}</strong>) does not have access to the uploaded schemas.
                    Upload one in <strong>Governance &amp; Audit</strong> or switch roles in the sidebar.
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    top_sel, top_pills = st.columns([2.4, 1.4], gap="medium", vertical_alignment="center")
    with top_sel:
        selected_idx = st.selectbox(
            "Approved Data Dictionary (RLS-Filtered)",
            range(len(schemas)),
            format_func=lambda i: (
                f"{schemas[i]['schema_name']} ({schemas[i]['vertical']}) · Owner: {schemas[i]['owner_name']}"
            ),
            label_visibility="collapsed",
        )
    with top_pills:
        st.markdown(
            """
            <div style="display:flex; justify-content:flex-end; align-items:center; gap:6px; flex-wrap:nowrap; white-space:nowrap;">
                <span class="tc-pill tc-pill-green">Owner Certified</span>
                <span class="tc-pill tc-pill-teal">Zero Live DB · Zero PII</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
    schema = schemas[selected_idx]
    metadata = schema.get("metadata_json") or {}

    sub_view = st.radio(
        "SchemaLens Workspace",
        [
            "1. Visual Table Link Map & Join Check",
            "2. Plain English → Safe SQL",
            "3. Legacy Script Audit",
        ],
        horizontal=True,
    )

    if sub_view.startswith("1."):
        warnings = metadata.get("join_warnings") or []
        if warnings:
            for w in warnings:
                st.markdown(
                    f"""
                    <div class="tc-join-warning">
                        <strong>{svg_icon("alert_triangle", 15, "#B45309")}Join Check Warning ({html.escape(w['edge'])}):</strong>
                        {html.escape(w['warning'])}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        with st.container(border=True):
            dot_str = schemalens.build_schema_graphviz(metadata)
            try:
                st.graphviz_chart(dot_str, width="stretch")
            except Exception:
                st.code(dot_str, language="dot")

        st.markdown("#### Certified Tables & Columns")
        tables = metadata.get("tables") or {}
        t_cols = st.columns(min(3, max(1, len(tables))), gap="medium")
        for idx, (tname, cols) in enumerate(tables.items()):
            with t_cols[idx % len(t_cols)]:
                rows_html = []
                for col in cols:
                    kt = (col.get("key_type") or "NONE").upper()
                    if kt == "PK":
                        key_pill = '<span class="tc-pill tc-pill-teal">PK</span>'
                    elif kt == "FK":
                        key_pill = '<span class="tc-pill tc-pill-amber">FK</span>'
                    else:
                        key_pill = ""
                    rows_html.append(
                        f'<div style="padding:6px 0; border-bottom:1px solid #F1F5F9; font-size:0.83rem;">'
                        f'<div style="display:flex; justify-content:space-between; align-items:center;">'
                        f'<strong><code>{html.escape(col.get("column_name", ""))}</code></strong>'
                        f'<span>{key_pill}<span style="color:#64748B; font-size:0.75rem;">{html.escape(col.get("data_type", ""))}</span></span>'
                        f"</div>"
                        f'<div style="color:#475569; font-size:0.76rem; margin-top:2px;">{html.escape(col.get("description", ""))}</div>'
                        f"</div>"
                    )
                st.markdown(
                    f"""
                    <div class="tc-table-card">
                        <div style="font-weight:800; color:#063B5C; font-size:0.95rem; margin-bottom:6px;">
                            {html.escape(tname)}
                        </div>
                        {''.join(rows_html)}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    elif sub_view.startswith("2."):
        s1_prompt, s2_prompt, _ = _build_dynamic_samples(metadata)
        sample_c1, sample_c2 = st.columns(2, gap="small")
        with sample_c1:
            if st.button(
                f'Sample 1: "{s1_prompt[:46]}"',
                icon=":material/terminal:",
                width="stretch",
            ):
                st.session_state["schemalens_nl_q"] = s1_prompt
        with sample_c2:
            if st.button(
                f'Sample 2: "{s2_prompt[:46]}"',
                icon=":material/terminal:",
                width="stretch",
            ):
                st.session_state["schemalens_nl_q"] = s2_prompt

        nl_question = st.text_input(
            "Describe the metric or query in plain English",
            key="schemalens_nl_q",
            placeholder=f"e.g., {s1_prompt}",
        )

        gen_clicked = st.button("Generate Safe SQL", icon=":material/code:", type="primary", width="content")
        sql_slot = st.empty()

        if gen_clicked:
            if not nl_question.strip():
                st.warning("Enter a plain-English analytics question.")
            elif not ai_client.is_configured():
                st.error("Synapse AI service is required to generate Safe SQL.")
            else:
                guard = guardllm.check_input(
                    nl_question,
                    mode=guard_mode,
                    user_email=user_email,
                    user_role=active_role,
                )
                if not guard.allowed:
                    st.markdown(
                        f'<div class="tc-guard-blocked">{svg_icon("ban", 16, "#991B1B")}{html.escape(guard.message)}</div>',
                        unsafe_allow_html=True,
                    )
                else:
                    if guard.had_pii:
                        st.markdown(
                            f'<div class="tc-guard-masked">{svg_icon("shield_check", 16, "#854D0E")}{html.escape(guard.message)}</div>',
                            unsafe_allow_html=True,
                        )
                    sql_slot.markdown(
                        render_shimmer_skeleton_html(
                            "Generating pre-aggregated Safe SQL grounded in approved Data Dictionary..."
                        ),
                        unsafe_allow_html=True,
                    )
                    res = schemalens.run_safe_sql(
                        guard.masked_text,
                        metadata,
                        user_email=user_email,
                        user_role=active_role,
                    )
                    st.session_state["schemalens_sql_res"] = res

        sql_res = st.session_state.get("schemalens_sql_res")
        if sql_res:
            with sql_slot.container():
                if sql_res.get("validation_errors"):
                    st.warning(
                        "SQL Validator flagged issues: " + " | ".join(sql_res["validation_errors"])
                    )
                _render_sql_card(
                    "Generated Safe SQL",
                    sql_res.get("sql", ""),
                    matches_rules=bool(sql_res.get("matches_bloomfire_rules"))
                    and bool(sql_res.get("validation_passed", True)),
                )
                st.markdown(f"**Why this SQL is safe:** {sql_res.get('explanation', '')}")
                if sql_res.get("join_warnings_addressed"):
                    st.info(
                        "Join Checks applied: " + " | ".join(sql_res["join_warnings_addressed"])
                    )

    else:
        _, _, starter_sql = _build_dynamic_samples(metadata)
        legacy_sql = st.text_area(
            "Paste a legacy SQL script to audit against certified metadata & Knowledge Base rules",
            value=starter_sql,
            height=210,
        )
        audit_clicked = st.button("Audit Script", icon=":material/policy:", type="primary", width="content")
        audit_slot = st.empty()

        if audit_clicked:
            if not legacy_sql.strip():
                st.warning("Paste an SQL script to audit.")
            elif not ai_client.is_configured():
                st.error("Synapse AI service is required to audit SQL scripts.")
            else:
                audit_slot.markdown(
                    render_shimmer_skeleton_html(
                        "Auditing table/column refs, 1:N joins, and Knowledge Base rules..."
                    ),
                    unsafe_allow_html=True,
                )
                audit_res = schemalens.run_legacy_audit(
                    legacy_sql,
                    metadata,
                    user_email=user_email,
                    user_role=active_role,
                )
                st.session_state["schemalens_audit_res"] = audit_res

        audit_res = st.session_state.get("schemalens_audit_res")
        if audit_res:
            with audit_slot.container():
                status = audit_res.get("status", "WARNINGS")
                pill_cls = (
                    "tc-pill-green"
                    if status == "PASS"
                    else ("tc-pill-red" if status == "FAILED" else "tc-pill-amber")
                )
                st.markdown(
                    f'<div class="tc-card"><span class="tc-pill {pill_cls}">Audit Status: {html.escape(status)}</span>'
                    f'<p style="margin:8px 0 0 0;">{html.escape(audit_res.get("summary", ""))}</p></div>',
                    unsafe_allow_html=True,
                )

                c1, c2, c3 = st.columns(3, gap="medium")
                with c1:
                    with st.container(border=True):
                        st.markdown("**Unknown / Deprecated Refs**")
                        for item in audit_res.get("unknown_or_deprecated") or ["None"]:
                            st.write(f"• {item}")
                with c2:
                    with st.container(border=True):
                        st.markdown("**1:N Join Duplication Risks**")
                        for item in audit_res.get("join_risks") or ["None"]:
                            st.write(f"• {item}")
                with c3:
                    with st.container(border=True):
                        st.markdown("**Bloomfire Rule Violations**")
                        for item in audit_res.get("rule_violations") or ["None"]:
                            st.write(f"• {item}")

                if audit_res.get("recommended_sql"):
                    _render_sql_card(
                        "Recommended Safe SQL",
                        audit_res["recommended_sql"],
                        matches_rules=True,
                    )


def render_schemalens_tab(active_role: str, user_email: str, guard_mode: str) -> None:
    """Render View 4: SchemaLens Data Map & Safe SQL."""
    _render_schemalens_fragment(active_role, user_email, guard_mode)
