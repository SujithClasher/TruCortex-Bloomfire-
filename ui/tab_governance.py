"""View 5: Governance & Audit — Document Publishing + Zero-PII Audit Log."""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from services import ai_client, impact_radar, ingestion, schemalens
from services.roleshield import ALL_ROLES
from services.supabase_client import fetch_audit_logs, fetch_documents, insert_audit_log

_STANDARD_AUDIT_ACTIONS = [
    "SEARCH",
    "PII_MASKED",
    "PII_BLOCKED",
    "ROLESHIELD_BLOCK",
    "ALERT_CONFIRMED",
    "SQL_GENERATED",
]


def _extract_provider_and_tokens(details: str) -> tuple[str, str]:
    """Parse provider engine and token count from audit_logs.details when present."""
    text = details or ""
    prov_m = re.search(r"Engine:\s*([^·\n]+)", text)
    provider = prov_m.group(1).strip() if prov_m else "-"
    tok_m = re.search(r"(?:Tokens used:\s*|Cached\s*·\s*|)(\d+)\s*(?:answer\s+)?tokens", text, re.IGNORECASE)
    if not tok_m:
        tok_m = re.search(r"Tokens used:\s*(\d+)", text, re.IGNORECASE)
    tokens = tok_m.group(1) if tok_m else "-"
    return provider, tokens


def render_governance_tab(active_role: str, user_email: str) -> None:
    """Render View 5: Governance & Audit — Upload Docs & Zero-PII Audit Log."""
    st.markdown("### Governance & Audit — Publishing & Zero-PII Telemetry")

    logs = fetch_audit_logs(limit=60)

    c1, c2, c3 = st.columns(3, gap="medium")
    with c1:
        with st.container(border=True):
            st.metric("Document Storage", "Single Master Vault", "Zero duplicate copies")
    with c2:
        with st.container(border=True):
            st.metric("PII Protection", "GuardLLM Active", "Zero raw PII stored")
    with c3:
        with st.container(border=True):
            st.metric("Compliance Audit Trail", f"{len(logs)} Events", "Live governance log")

    up_col, dict_col = st.columns([3, 2], gap="large")

    with up_col:
        with st.container(border=True):
            st.markdown("#### Upload Knowledge Document (PDF, PPTX, DOCX, XLSX)")
            with st.form("doc_upload_form"):
                uploaded = st.file_uploader(
                    "Choose document (max 15 MB)",
                    type=["pdf", "pptx", "docx", "xlsx", "txt"],
                )
                title = st.text_input("Document Title", placeholder="e.g., CIR v5.0 Addendum")
                r1, r2, r3 = st.columns(3)
                doc_type = r1.selectbox("Doc Type", ["Policy", "SOP", "Product Deck", "Tech Spec"])
                product_line = r2.text_input("Product Line", value="Consumer CIR")
                version = r3.text_input("Version", value="v5.0")

                r4, r5 = st.columns(2)
                status = r4.selectbox("Approval Status", ["Approved", "Under Review", "Outdated"])
                owner_name = r5.text_input("Document Owner", value=user_email.split("@")[0].title())

                allowed_roles = st.multiselect(
                    "Document-Level Allowed Roles",
                    ALL_ROLES,
                    default=ALL_ROLES,
                )
                use_docling = st.checkbox(
                    "Complex Table & Layout Extraction Mode",
                    value=False,
                    help="Enable for dense multi-column financial tables or scanned forms.",
                )
                run_radar = st.checkbox(
                    "Run Cross-Functional Impact Radar after publishing",
                    value=True,
                )
                submit_doc = st.form_submit_button(
                    "Publish to Bloomfire Knowledge Base",
                    icon=":material/cloud_upload:",
                    type="primary",
                    width="stretch",
                )

            if submit_doc:
                if not uploaded:
                    st.warning("Please select a file to upload.")
                elif not title.strip():
                    st.warning("Please enter a Document Title.")
                elif not allowed_roles:
                    st.warning("Select at least one allowed role.")
                else:
                    raw_bytes = uploaded.getvalue()
                    with st.spinner("Publishing to Bloomfire vault, applying RoleShield tags, and indexing..."):
                        doc_row, chunks = ingestion.ingest_document_bytes(
                            file_bytes=raw_bytes,
                            filename=uploaded.name,
                            title=title.strip(),
                            doc_type=doc_type,
                            product_line=product_line.strip(),
                            version=version.strip(),
                            status=status,
                            owner_name=owner_name.strip(),
                            allowed_roles=allowed_roles,
                            use_docling=use_docling,
                        )
                        del raw_bytes
                        insert_audit_log(
                            user_email=user_email,
                            user_role=active_role,
                            action_type="DOC_INGESTED",
                            masked_input=f"{title} ({version})",
                            details=f"Ingested {len(chunks)} chunks into {doc_row['storage_path']}",
                        )
                        alerts_created = []
                        if run_radar and ai_client.is_configured():
                            alerts_created = impact_radar.analyze_document_impact(doc_row, chunks)

                    st.success(
                        f"Ingested **{doc_row['title']}** ({len(chunks)} chunks). "
                        f"Impact Radar flagged **{len(alerts_created)}** conflict(s)."
                    )

    with dict_col:
        with st.container(border=True):
            st.markdown("#### Upload Excel Data Dictionary (SchemaLens)")
            with st.form("schema_upload_form"):
                dict_file = st.file_uploader(
                    "Excel Data Dictionary (.xlsx)",
                    type=["xlsx"],
                    key="dict_uploader",
                )
                schema_name = st.text_input("Schema Name", placeholder="e.g., Commercial Bureau Schema")
                vertical = st.text_input("Business Vertical", value="Commercial Bureau")
                schema_roles = st.multiselect(
                    "Allowed Roles",
                    ALL_ROLES,
                    default=["Analytics", "Technical", "Product", "Admin"],
                )
                submit_dict = st.form_submit_button(
                    "Upload Data Dictionary",
                    icon=":material/upload_file:",
                    width="stretch",
                )

            if submit_dict:
                if not dict_file or not schema_name.strip():
                    st.warning("Provide an Excel file and Schema Name.")
                else:
                    try:
                        raw = dict_file.getvalue()
                        row = schemalens.ingest_schema_dictionary(
                            file_bytes=raw,
                            filename=dict_file.name,
                            schema_name=schema_name.strip(),
                            vertical=vertical.strip(),
                            allowed_roles=schema_roles or ["Analytics", "Technical", "Admin"],
                            owner_name=user_email,
                        )
                        del raw
                        insert_audit_log(
                            user_email=user_email,
                            user_role=active_role,
                            action_type="SCHEMA_INGESTED",
                            masked_input=schema_name.strip(),
                            details=f"Uploaded Excel dictionary to {row['storage_path']}",
                        )
                        st.success(f"SchemaLens dictionary **{schema_name}** saved!")
                    except Exception as exc:
                        st.error(f"Dictionary parse failed: {exc}")

    # ── Document Registry ─────────────────────────────────────────────────────
    st.divider()
    st.markdown("#### Document Registry")
    try:
        all_docs = fetch_documents(role_filter=active_role)
        if all_docs:
            registry_rows = []
            for d in all_docs:
                registry_rows.append({
                    "Title": d.get("title", ""),
                    "Version": d.get("version", ""),
                    "Status": d.get("status", ""),
                    "Owner": d.get("owner_name", ""),
                    "Allowed Roles": ", ".join(d.get("allowed_roles") or []),
                    "Source": d.get("source_system") or d.get("doc_type", ""),
                })
            df_registry = pd.DataFrame(registry_rows)
            st.dataframe(df_registry, width="stretch", hide_index=True)
        else:
            st.info("No documents published to the knowledge base yet.")
    except Exception as exc:
        st.warning(f"Could not load document registry: {exc}")

    # ── Zero-PII Audit Log (isolated fragment for smooth filtering) ──────────
    st.divider()
    _render_audit_log_fragment()


@st.fragment
def _render_audit_log_fragment() -> None:
    """Isolated Audit Log filter & table fragment."""
    logs = fetch_audit_logs(limit=60)
    st.markdown("#### Zero-PII Governance & Security Audit Log")
    if not logs:
        st.info("No audit log entries recorded yet.")
        return

    observed_actions = {str(l.get("action_type", "")) for l in logs if l.get("action_type")}
    extra_actions = sorted(observed_actions - set(_STANDARD_AUDIT_ACTIONS))
    action_types = ["All"] + _STANDARD_AUDIT_ACTIONS + extra_actions
    chosen_action = st.selectbox("Filter by Action Type", action_types)
    if chosen_action != "All":
        logs = [l for l in logs if l.get("action_type") == chosen_action]

    if not logs:
        st.info(f"No `{chosen_action}` audit events recorded yet.")
        return

    audit_rows = []
    for entry in logs:
        provider, tokens = _extract_provider_and_tokens(str(entry.get("details") or ""))
        lat_val = entry.get("latency_ms")
        audit_rows.append({
            "Timestamp": str(entry.get("created_at") or ""),
            "Role": str(entry.get("user_role") or ""),
            "Action": str(entry.get("action_type") or ""),
            "Masked Input": str(entry.get("masked_input") or "-"),
            "Provider": provider,
            "Tokens": tokens,
            "Latency (ms)": int(lat_val) if lat_val is not None else None,
        })
    df_logs = pd.DataFrame(audit_rows)
    df_logs["Latency (ms)"] = pd.to_numeric(df_logs["Latency (ms)"], errors="coerce").astype("Int64")
    st.dataframe(df_logs, width="stretch", hide_index=True)
