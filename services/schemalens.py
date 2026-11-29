"""SchemaLens: Excel Data Dictionary parser, Join Check warnings, Graphviz map, Safe SQL & Script Audit.

Operates 100% on owner-approved Excel metadata—zero live DB access and zero customer PII.
"""

from __future__ import annotations

import io
import re
import uuid
from typing import Any

from services import ai_client
from services.embeddings import embed_query
from services.supabase_client import (
    insert_audit_log,
    insert_schema_dictionary,
    match_documents_hybrid_rls,
    upload_bytes,
)


def _locate_header_index(rows: list[tuple[Any, ...]], required_col: str) -> int:
    """Find the header row index (scanning top rows so optional title banners are skipped)."""
    for idx, row in enumerate(rows[:6]):
        lowered = {str(h or "").strip().lower() for h in row}
        if required_col in lowered:
            return idx
    return 0


def parse_excel_dictionary(file_bytes: bytes) -> dict[str, Any]:
    """Parse Tables_Columns and Relationships sheets from an owner-approved Excel Data Dictionary."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        sheet_map = {name.lower(): name for name in wb.sheetnames}
        tc_sheet_name = sheet_map.get("tables_columns")
        rel_sheet_name = sheet_map.get("relationships")

        if not tc_sheet_name or not rel_sheet_name:
            raise ValueError(
                "Excel Data Dictionary must contain 'Tables_Columns' and 'Relationships' sheets."
            )

        tables: dict[str, list[dict[str, str]]] = {}
        ws_tc = wb[tc_sheet_name]
        rows_tc = list(ws_tc.iter_rows(values_only=True))
        if rows_tc:
            hdr_idx = _locate_header_index(rows_tc, "table_name")
            headers = [str(h or "").strip().lower() for h in rows_tc[hdr_idx]]
            for row in rows_tc[hdr_idx + 1 :]:
                if not any(row):
                    continue
                rec = {headers[i]: str(row[i] or "").strip() for i in range(min(len(headers), len(row)))}
                tname = rec.get("table_name", "")
                if not tname:
                    continue
                tables.setdefault(tname, []).append(
                    {
                        "column_name": rec.get("column_name", ""),
                        "data_type": rec.get("data_type", "STRING"),
                        "key_type": rec.get("key_type", "NONE").upper(),
                        "description": rec.get("description", ""),
                    }
                )

        relationships: list[dict[str, str]] = []
        join_warnings: list[dict[str, str]] = []
        ws_rel = wb[rel_sheet_name]
        rows_rel = list(ws_rel.iter_rows(values_only=True))
        if rows_rel:
            hdr_r_idx = _locate_header_index(rows_rel, "from_table")
            headers_r = [str(h or "").strip().lower() for h in rows_rel[hdr_r_idx]]
            for row in rows_rel[hdr_r_idx + 1 :]:
                if not any(row):
                    continue
                rec = {headers_r[i]: str(row[i] or "").strip() for i in range(min(len(headers_r), len(row)))}
                from_t = rec.get("from_table", "")
                to_t = rec.get("to_table", "")
                if not from_t or not to_t:
                    continue
                card = rec.get("cardinality", "1:1").upper()
                note = rec.get("join_note", "")
                rel_obj = {
                    "from_table": from_t,
                    "from_column": rec.get("from_column", ""),
                    "to_table": to_t,
                    "to_column": rec.get("to_column", ""),
                    "cardinality": card,
                    "join_note": note,
                }
                relationships.append(rel_obj)
                if card in ("1:N", "N:M", "N:1"):
                    join_warnings.append(
                        {
                            "edge": f"{from_t}.{rel_obj['from_column']} → {to_t}.{rel_obj['to_column']} ({card})",
                            "warning": note
                            or f"Cardinality {card}: pre-aggregate {to_t} before joining to {from_t} to prevent duplicate rows.",
                        }
                    )

        return {
            "tables": tables,
            "relationships": relationships,
            "join_warnings": join_warnings,
        }
    finally:
        wb.close()


def ingest_schema_dictionary(
    *,
    file_bytes: bytes,
    filename: str,
    schema_name: str,
    vertical: str,
    allowed_roles: list[str],
    owner_name: str,
) -> dict[str, Any]:
    """Upload Excel Data Dictionary to Supabase Storage and store parsed metadata_json."""
    metadata_json = parse_excel_dictionary(file_bytes)
    storage_path = f"schemas/{uuid.uuid4().hex[:8]}_{filename.replace(' ', '_')}"
    upload_bytes(
        storage_path,
        file_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    return insert_schema_dictionary(
        {
            "schema_name": schema_name,
            "vertical": vertical,
            "allowed_roles": allowed_roles,
            "storage_path": storage_path,
            "metadata_json": metadata_json,
            "owner_name": owner_name,
            "status": "Approved",
        }
    )


def build_schema_graphviz(metadata_json: dict[str, Any]) -> str:
    """Build a crisp TransUnion CIBIL Graphviz DOT diagram with amber Join Check edges."""
    lines = [
        "digraph SchemaLens {",
        '  graph [rankdir=LR, bgcolor="transparent", pad="0.2"];',
        '  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10, color="#007A8C", fillcolor="#F1F7FA", fontcolor="#063B5C"];',
        '  edge [fontname="Helvetica", fontsize=9];',
    ]

    tables = metadata_json.get("tables", {})
    for tname, cols in tables.items():
        pk_cols = [c["column_name"] for c in cols if c.get("key_type") == "PK"]
        fk_cols = [c["column_name"] for c in cols if c.get("key_type") == "FK"]
        preview_cols = [c["column_name"] for c in cols[:4]]
        label_lines = [f"{tname} ({len(cols)} cols)"]
        if pk_cols:
            label_lines.append("PK: " + ", ".join(pk_cols))
        if fk_cols:
            label_lines.append("FK: " + ", ".join(fk_cols))
        label_lines.append("Cols: " + ", ".join(preview_cols) + ("..." if len(cols) > 4 else ""))
        label = "\\n".join(label_lines)
        lines.append(f'  "{tname}" [label="{label}"];')

    for rel in metadata_json.get("relationships", []):
        card = rel.get("cardinality", "1:1").upper()
        is_risky = card in ("1:N", "N:M")
        color = "#D97706" if is_risky else "#007A8C"
        style = "bold" if is_risky else "solid"
        warn = " ⚠ Join Check" if is_risky else ""
        edge_label = f"{rel.get('from_column')} → {rel.get('to_column')} ({card}{warn})"
        lines.append(
            f'  "{rel["from_table"]}" -> "{rel["to_table"]}" '
            f'[label="{edge_label}", color="{color}", fontcolor="{color}", style="{style}"];'
        )

    lines.append("}")
    return "\n".join(lines)


def _fetch_bloomfire_rules(query_text: str, active_role: str) -> list[str]:
    """Retrieve top 3 approved Bloomfire rule snippets (<= 300 chars each) to ground SQL."""
    try:
        vec = embed_query(query_text)
        chunks = match_documents_hybrid_rls(query_text, vec, match_count=3, active_role=active_role)
        return [
            f"[{c.get('doc_title')} {c.get('doc_version')}] {(c.get('content') or '')[:300]}"
            for c in chunks[:3]
        ]
    except Exception:
        return []


def validate_generated_sql(sql_text: str, metadata_json: dict[str, Any]) -> list[str]:
    """Verify generated SQL uses only certified tables/columns and pre-aggregates 1:N joins."""
    if not sql_text or not sql_text.strip():
        return ["Generated SQL is empty."]

    errors: list[str] = []
    tables = metadata_json.get("tables") or {}
    table_lookup = {t.upper(): t for t in tables}
    table_cols = {
        t.upper(): {c["column_name"].upper() for c in cols if c.get("column_name")}
        for t, cols in tables.items()
    }
    all_known_cols = {col for cols in table_cols.values() for col in cols}

    # Check for forbidden raw PII column names
    for pii_col in ("pan_number", "aadhaar", "aadhar", "phone_number", "mobile_number"):
        if re.search(rf"\b{pii_col}\b", sql_text, re.IGNORECASE):
            errors.append(f"PII column '{pii_col}' is forbidden in SchemaLens SQL.")

    # Extract CTE names defined via WITH cte_name AS (...) or , cte_name AS (...)
    cte_names = {
        m.group(1).upper()
        for m in re.finditer(r"(?:WITH|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", sql_text, re.IGNORECASE)
    }

    # Map aliases -> base table (or CTE)
    alias_to_source: dict[str, str] = {}
    referenced_base_tables: set[str] = set()
    sql_keywords = {
        "ON", "WHERE", "GROUP", "ORDER", "HAVING", "LIMIT", "JOIN", "INNER",
        "LEFT", "RIGHT", "FULL", "CROSS", "UNION", "SELECT", "SET", "AS",
    }

    for m in re.finditer(
        r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?",
        sql_text,
        re.IGNORECASE,
    ):
        tbl_upper = m.group(1).upper()
        alias_raw = m.group(2)
        if tbl_upper not in table_lookup and tbl_upper not in cte_names:
            errors.append(f"Unknown table '{m.group(1)}' not in certified Data Dictionary.")
        if tbl_upper in table_lookup:
            referenced_base_tables.add(tbl_upper)
        alias_to_source[tbl_upper] = tbl_upper
        if alias_raw and alias_raw.upper() not in sql_keywords:
            alias_to_source[alias_raw.upper()] = tbl_upper

    # Validate qualified column references (alias.col or TABLE.col)
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b", sql_text):
        qualifier = m.group(1).upper()
        col = m.group(2).upper()
        src = alias_to_source.get(qualifier)
        if src and src in table_cols:
            if col not in table_cols[src]:
                errors.append(f"Column '{m.group(1)}.{m.group(2)}' does not exist on table '{src}'.")
        elif src and src in cte_names:
            # Allow CTE output aliases, but catch obvious fabricated base columns if not in dictionary or SQL AS aliases
            as_aliases = {
                a.group(1).upper()
                for a in re.finditer(r"\bAS\s+([A-Za-z_][A-Za-z0-9_]*)\b", sql_text, re.IGNORECASE)
            }
            if col not in all_known_cols and col not in as_aliases:
                errors.append(f"Column '{m.group(2)}' referenced from CTE '{src}' is not in Data Dictionary.")

    # Verify 1:N / N:M child tables are pre-aggregated (GROUP BY inside CTE/subquery) when joined to parent
    for rel in metadata_json.get("relationships") or []:
        card = (rel.get("cardinality") or "").upper()
        if card not in ("1:N", "N:M"):
            continue
        parent_u = (rel.get("from_table") or "").upper()
        child_u = (rel.get("to_table") or "").upper()
        if parent_u in referenced_base_tables and child_u in referenced_base_tables:
            # Check that child_u appears inside a CTE or subquery block containing GROUP BY
            cte_blocks = re.findall(
                r"AS\s*\((.*?)\)(?=\s*,|\s*SELECT\b)",
                sql_text,
                re.IGNORECASE | re.DOTALL,
            )
            subquery_blocks = re.findall(
                r"\(\s*SELECT\b.*?\bGROUP\s+BY\b.*?\)",
                sql_text,
                re.IGNORECASE | re.DOTALL,
            )
            aggregated_blocks = [
                blk for blk in (cte_blocks + subquery_blocks)
                if re.search(rf"\b{child_u}\b", blk, re.IGNORECASE)
                and re.search(r"\bGROUP\s+BY\b", blk, re.IGNORECASE)
            ]
            if not aggregated_blocks:
                errors.append(
                    f"Unsafe {card} join: '{child_u}' must be pre-aggregated with GROUP BY in a CTE/subquery before joining '{parent_u}'."
                )

    return errors


def run_safe_sql(
    question: str,
    metadata_json: dict[str, Any],
    user_email: str,
    user_role: str,
) -> dict[str, Any]:
    """Generate Safe Spark SQL grounded in metadata_json + Bloomfire rules with 1-shot validation retry."""
    rules = _fetch_bloomfire_rules(question, user_role)
    result = ai_client.generate_safe_sql(question, metadata_json, rules)
    total_tokens = int(result.get("tokens_used", 0))
    errors = validate_generated_sql(result.get("sql", ""), metadata_json)
    retried = False
    if errors:
        retried = True
        result = ai_client.generate_safe_sql(
            question, metadata_json, rules, validation_feedback=errors
        )
        total_tokens += int(result.get("tokens_used", 0))
        errors = validate_generated_sql(result.get("sql", ""), metadata_json)

    provider_used = result.get("provider_used", "Groq")
    insert_audit_log(
        user_email=user_email,
        user_role=user_role,
        action_type="SQL_GENERATED",
        masked_input=question[:300],
        details=f"Provider: {provider_used} · Tokens used: {total_tokens} (validated={len(errors) == 0}, retried={retried})",
    )
    result["bloomfire_rules_used"] = rules
    result["validation_passed"] = len(errors) == 0
    result["validation_errors"] = errors
    result["retried"] = retried
    result["tokens_used"] = total_tokens
    return result


def run_legacy_audit(
    sql_text: str,
    metadata_json: dict[str, Any],
    user_email: str,
    user_role: str,
) -> dict[str, Any]:
    """Audit a legacy SQL script against the certified dictionary + Bloomfire rules."""
    rules = _fetch_bloomfire_rules(sql_text[:400], user_role)
    result = ai_client.audit_legacy_sql(sql_text, metadata_json, rules)
    provider_used = result.get("provider_used", "Groq")
    insert_audit_log(
        user_email=user_email,
        user_role=user_role,
        action_type="SQL_AUDITED",
        masked_input=sql_text[:300],
        details=f"Provider: {provider_used} · Tokens used: {result.get('tokens_used', 0)} · Audit status: {result.get('status')}",
    )
    result["bloomfire_rules_used"] = rules
    return result
