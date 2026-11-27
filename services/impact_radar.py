"""Cross-Functional Impact & Conflict Radar with Human Gate persistence."""

from __future__ import annotations

from typing import Any

from services import ai_client
from services.embeddings import embed_query
from services.supabase_client import (
    fetch_document_chunks,
    fetch_documents,
    fetch_impact_alerts,
    insert_audit_log,
    insert_impact_alert,
    match_documents_hybrid_rls,
    update_impact_alert,
)


def _infer_team_from_doc(doc: dict[str, Any]) -> str:
    """Infer primary owning team label for an affected document."""
    doc_type = doc.get("doc_type", "")
    roles = doc.get("allowed_roles") or []
    if doc_type == "SOP" or "Operations" in roles and "Technical" not in roles:
        return "Operations"
    if doc_type == "Tech Spec":
        return "Technical"
    if doc_type == "Product Deck":
        return "Sales"
    for candidate in ("Operations", "Technical", "Sales", "Product", "Analytics"):
        if candidate in roles:
            return candidate
    return "Operations"


def analyze_document_impact(
    trigger_doc: dict[str, Any],
    trigger_chunks: list[dict[str, Any]],
    similarity_threshold: float = 0.50,
) -> list[dict[str, Any]]:
    """Compare a newly ingested/updated spec against linked cross-team docs and create alerts."""
    if not trigger_chunks:
        return []

    combined_trigger = "\n\n".join(
        (c.get("content") or "")[:1100] for c in trigger_chunks[:3]
    )[:1100]
    query_vec = embed_query(combined_trigger[:600])

    # Retrieve top linked chunks across all roles (radar scans cross-functionally)
    matches = match_documents_hybrid_rls(
        combined_trigger[:350], query_vec, match_count=10, active_role="Admin"
    )

    # Also inspect existing documents as fallback if vector similarity is tight
    all_docs = {d["id"]: d for d in fetch_documents(role_filter="Admin")}

    candidate_docs: dict[str, list[str]] = {}
    for m in matches:
        doc_id = m.get("document_id")
        if not doc_id or doc_id == trigger_doc["id"]:
            continue
        if float(m.get("similarity", 0.0)) >= similarity_threshold:
            if len(candidate_docs.get(doc_id, [])) < 3:
                candidate_docs.setdefault(doc_id, []).append((m.get("content") or "")[:1100])

    # Ensure key cross-team docs are checked even if vector score is slightly below threshold
    if not candidate_docs:
        for doc_id, d in all_docs.items():
            if doc_id != trigger_doc["id"] and d.get("doc_type") in ("SOP", "Tech Spec", "Product Deck"):
                chunks = fetch_document_chunks(doc_id)
                if chunks:
                    candidate_docs[doc_id] = [(c["content"] or "")[:1100] for c in chunks[:3]]

    created_alerts: list[dict[str, Any]] = []
    existing_alerts = fetch_impact_alerts()
    existing_pairs = {
        (a["trigger_doc_id"], a["affected_doc_id"])
        for a in existing_alerts
        if a.get("status") == "pending"
    }

    for affected_id, snippets in candidate_docs.items():
        if (trigger_doc["id"], affected_id) in existing_pairs:
            continue
        affected_doc = all_docs.get(affected_id)
        if not affected_doc:
            continue

        affected_team = _infer_team_from_doc(affected_doc)
        existing_text = "\n\n".join(snippets)[:1100]

        conflict = ai_client.detect_conflicts(
            new_doc_title=f"{trigger_doc['title']} ({trigger_doc['version']})",
            new_text=combined_trigger,
            existing_doc_title=f"{affected_doc['title']} ({affected_doc['version']})",
            existing_text=existing_text,
            affected_team=affected_team,
        )
        if not conflict:
            continue

        saved = insert_impact_alert(
            {
                "trigger_doc_id": trigger_doc["id"],
                "affected_doc_id": affected_id,
                "affected_team": affected_team,
                "severity": conflict["severity"],
                "old_excerpt": conflict["old_excerpt"],
                "new_excerpt": conflict["new_excerpt"],
                "ai_summary": conflict["ai_summary"],
                "status": "pending",
            }
        )
        created_alerts.append(saved)

    return created_alerts


def simulate_cir_v5_scan(user_email: str, user_role: str) -> list[dict[str, Any]]:
    """Run live Impact Radar scan using the seeded CIR v5.0 Specification document."""
    docs = fetch_documents(role_filter="Admin")
    trigger_doc = next(
        (d for d in docs if "CIR" in d.get("title", "") and "5.0" in (d.get("version", "") + d.get("title", ""))),
        None,
    )
    if not trigger_doc:
        return []
    chunks = fetch_document_chunks(trigger_doc["id"])
    created = analyze_document_impact(trigger_doc, chunks, similarity_threshold=0.45)
    insert_audit_log(
        user_email=user_email,
        user_role=user_role,
        action_type="RADAR_SCAN",
        masked_input=f"Simulated scan on {trigger_doc['title']}",
        details=f"Flagged {len(created)} new cross-functional alert(s)",
    )
    return created


def review_alert(
    alert_id: str,
    decision: str,  # 'confirmed' or 'dismissed'
    reviewer_email: str,
    reviewer_role: str,
) -> dict[str, Any]:
    """Execute the Human Gate decision (Confirm & Assign / Dismiss) and write audit log."""
    updated = update_impact_alert(alert_id, status=decision, reviewed_by=reviewer_email)
    action = "ALERT_CONFIRMED" if decision == "confirmed" else "ALERT_DISMISSED"
    insert_audit_log(
        user_email=reviewer_email,
        user_role=reviewer_role,
        action_type=action,
        masked_input=f"Alert {alert_id[:8]}",
        details=f"Human Gate decision: {decision}",
    )
    return updated
