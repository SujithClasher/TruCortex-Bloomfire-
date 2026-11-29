"""Supabase client, Auth/Role Switcher, Storage (BytesIO-only), and DB/RLS helpers."""

from __future__ import annotations

import io
import os
import tomllib
from pathlib import Path
from typing import Any

BUCKET_NAME = "trucortex-docs"

DEMO_ACCOUNTS: dict[str, dict[str, str]] = {
    "Product": {
        "email": "product@cibil-demo.in",
        "full_name": "Ananya Sharma (Product Lead)",
        "department": "Commercial & Consumer Product",
        "role_tier": "Product",
    },
    "Analytics": {
        "email": "analytics@cibil-demo.in",
        "full_name": "Rohan Kulkarni (Senior Analyst)",
        "department": "Data Science & Analytics",
        "role_tier": "Analytics",
    },
    "Technical": {
        "email": "technical@cibil-demo.in",
        "full_name": "Vikram Nair (Platform Architect)",
        "department": "Engineering & API Platform",
        "role_tier": "Technical",
    },
    "Sales": {
        "email": "sales@cibil-demo.in",
        "full_name": "Meera Iyer (Enterprise Sales)",
        "department": "Lender Solutions & Sales",
        "role_tier": "Sales",
    },
    "Operations": {
        "email": "operations@cibil-demo.in",
        "full_name": "Karthik Rao (Bureau Operations)",
        "department": "Dispute & Bureau Operations",
        "role_tier": "Operations",
    },
}

DEMO_DEFAULT_PASSWORD = "CibilDemo!2026"


def get_secret(key: str, default: str = "") -> str:
    """Read a secret from st.secrets, .streamlit/secrets.toml, or environment."""
    try:
        import streamlit as st

        if key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass

    secrets_file = Path(__file__).resolve().parent.parent / ".streamlit" / "secrets.toml"
    if secrets_file.exists():
        try:
            with secrets_file.open("rb") as f:
                data = tomllib.load(f)
            if key in data and str(data[key]).strip():
                return str(data[key]).strip()
        except Exception:
            pass

    return os.environ.get(key, default).strip()


def is_configured() -> bool:
    """Return True when valid Supabase URL and Anon Key are provided."""
    url = get_secret("SUPABASE_URL")
    key = get_secret("SUPABASE_ANON_KEY")
    if not url or not key:
        return False
    if "YOUR_PROJECT_ID" in url or "YOUR_SUPABASE_ANON_KEY" in key:
        return False
    return url.startswith("https://")


def get_client(access_token: str | None = None):
    """Create a Supabase client, optionally scoped to an authenticated user JWT."""
    from supabase import ClientOptions, create_client

    url = get_secret("SUPABASE_URL")
    anon_key = get_secret("SUPABASE_ANON_KEY")
    if not url or not anon_key:
        raise RuntimeError(
            "Supabase credentials missing. Configure SUPABASE_URL and SUPABASE_ANON_KEY in .streamlit/secrets.toml."
        )
    options = (
        ClientOptions(headers={"Authorization": f"Bearer {access_token}"})
        if access_token
        else None
    )
    client = create_client(url, anon_key, options=options)
    if access_token:
        client.postgrest.auth(access_token)
    return client


def get_admin_client():
    """Return a Supabase service-role client (for seed_demo.py and admin bootstrapping)."""
    from supabase import create_client

    url = get_secret("SUPABASE_URL")
    service_key = get_secret("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not service_key or "YOUR_SUPABASE_SERVICE_ROLE_KEY" in service_key:
        return None
    return create_client(url, service_key)


def get_active_token() -> str | None:
    """Return current authenticated user access_token from Streamlit session state if present."""
    try:
        import streamlit as st

        return st.session_state.get("sb_access_token")
    except Exception:
        return None


def sign_in_email_password(email: str, password: str) -> dict[str, Any]:
    """Sign in via Supabase Auth and return user/profile/token metadata."""
    client = get_client()
    resp = client.auth.sign_in_with_password({"email": email, "password": password})
    session = resp.session
    user = resp.user
    if not session or not user:
        raise RuntimeError("Authentication failed: invalid credentials.")

    authed = get_client(session.access_token)
    prof_res = (
        authed.table("profiles")
        .select("*")
        .eq("id", user.id)
        .limit(1)
        .execute()
    )
    profile = prof_res.data[0] if prof_res.data else {
        "id": user.id,
        "email": user.email,
        "full_name": user.email,
        "role_tier": "Sales",
        "department": "General",
    }
    return {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "user_id": user.id,
        "profile": profile,
    }


def switch_demo_role(role_tier: str) -> dict[str, Any]:
    """Authenticate as the pre-seeded demo account for the chosen role so RLS is live."""
    meta = DEMO_ACCOUNTS.get(role_tier)
    if not meta:
        raise ValueError(f"Unknown demo role: {role_tier}")
    try:
        return sign_in_email_password(meta["email"], DEMO_DEFAULT_PASSWORD)
    except Exception:
        # Fallback preview mode if demo auth accounts have not been seeded yet
        return {
            "access_token": None,
            "refresh_token": None,
            "user_id": None,
            "profile": meta,
            "preview_only": True,
        }


def _token_cache_key() -> str:
    """Scope cached Supabase reads strictly to the active user JWT so RLS is never leaked across roles."""
    return get_active_token() or "__anon__"


def _cache_data_safe(ttl: int = 30):
    """Apply @st.cache_data when Streamlit is available, falling back to a passthrough in bare scripts."""
    try:
        import streamlit as st

        return st.cache_data(ttl=ttl, show_spinner=False)
    except Exception:
        def _decorator(fn):
            fn.clear = lambda: None  # type: ignore[attr-defined]
            return fn
        return _decorator


@_cache_data_safe(ttl=120)
def _cached_download_bytes(storage_path: str, token_key: str) -> bytes:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    return client.storage.from_(BUCKET_NAME).download(storage_path)


@_cache_data_safe(ttl=30)
def _cached_fetch_documents(token_key: str) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    res = client.table("documents").select("*").order("created_at", desc=True).execute()
    return res.data or []


def clear_document_caches() -> None:
    _cached_fetch_documents.clear()
    _cached_download_bytes.clear()


def upload_bytes(storage_path: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    """Upload raw bytes directly to Supabase Storage without touching local disk."""
    client = get_client(get_active_token())
    client.storage.from_(BUCKET_NAME).upload(
        path=storage_path,
        file=data,
        file_options={"content-type": content_type, "upsert": "true"},
    )
    clear_document_caches()
    return storage_path


def download_bytes(storage_path: str) -> io.BytesIO:
    """Download an object from Supabase Storage strictly into an in-memory BytesIO buffer."""
    raw = _cached_download_bytes(storage_path, _token_cache_key())
    buf = io.BytesIO(raw)
    buf.seek(0)
    return buf


def fetch_documents(role_filter: str | None = None) -> list[dict[str, Any]]:
    """Fetch documents visible to the active role (cached 30s, RLS-scoped by JWT)."""
    rows = [dict(r) for r in _cached_fetch_documents(_token_cache_key())]
    if role_filter and role_filter != "Admin":
        rows = [r for r in rows if role_filter in (r.get("allowed_roles") or [])]
    return rows


def insert_document(doc_record: dict[str, Any]) -> dict[str, Any]:
    """Insert a document metadata row and invalidate the document registry cache."""
    client = get_client(get_active_token())
    res = client.table("documents").insert(doc_record).execute()
    if not res.data:
        raise RuntimeError("Failed to insert document metadata.")
    clear_document_caches()
    return res.data[0]


def delete_document(doc_id: str, storage_path: str | None = None) -> None:
    """Delete a document (cascades chunks/alerts), remove its storage file, and clear caches."""
    clients = [get_client(get_active_token())]
    if get_secret("SUPABASE_SERVICE_ROLE_KEY"):
        try:
            clients.append(get_admin_client())
        except Exception:
            pass
    last_exc: Exception | None = None
    deleted = False
    for cl in clients:
        try:
            if storage_path:
                try:
                    cl.storage.from_(BUCKET_NAME).remove([storage_path])
                except Exception:
                    pass
            cl.table("documents").delete().eq("id", doc_id).execute()
            deleted = True
            break
        except Exception as exc:
            last_exc = exc
    if not deleted and last_exc:
        raise last_exc
    clear_document_caches()
    _cached_fetch_document_chunks.clear()
    clear_alert_caches()


def insert_chunks_batch(chunks: list[dict[str, Any]], batch_size: int = 25) -> int:
    """Insert document chunks + embeddings in small batches."""
    client = get_client(get_active_token())
    inserted = 0
    for idx in range(0, len(chunks), batch_size):
        batch = chunks[idx : idx + batch_size]
        client.table("document_chunks").insert(batch).execute()
        inserted += len(batch)
    _cached_fetch_document_chunks.clear()
    return inserted


def match_documents_rls(
    query_embedding: list[float],
    match_count: int = 5,
    active_role: str | None = None,
) -> list[dict[str, Any]]:
    """Call pre-retrieval role-filtered pgvector search RPC."""
    client = get_client(get_active_token())
    params: dict[str, Any] = {
        "query_embedding": query_embedding,
        "match_count": match_count,
    }
    if active_role:
        params["active_role"] = active_role
    res = client.rpc("match_documents_rls", params).execute()
    return res.data or []


def match_documents_hybrid_rls(
    query_text: str,
    query_embedding: list[float],
    match_count: int = 6,
    active_role: str | None = None,
) -> list[dict[str, Any]]:
    """Call Hybrid RRF (pgvector + FTS) role-filtered RPC with graceful fallback."""
    client = get_client(get_active_token())
    params: dict[str, Any] = {
        "query_text": query_text,
        "query_embedding": query_embedding,
        "match_count": match_count,
    }
    if active_role:
        params["active_role"] = active_role
    try:
        res = client.rpc("match_documents_hybrid_rls", params).execute()
        return res.data or []
    except Exception:
        # Fallback if migration SQL has not yet been applied
        return match_documents_rls(query_embedding, match_count=match_count, active_role=active_role)


def check_restricted_match_exists(
    query_embedding: list[float],
    active_role: str | None = None,
) -> bool:
    """Return True if restricted chunks match the query more closely than permitted chunks."""
    client = get_client(get_active_token())
    params: dict[str, Any] = {"query_embedding": query_embedding}
    if active_role:
        params["active_role"] = active_role
    try:
        res = client.rpc("check_restricted_match_exists", params).execute()
        return bool(res.data)
    except Exception:
        return False


def check_restricted_slide_exists(
    target_slide: int,
    doc_hint: str = "",
    active_role: str | None = None,
) -> bool:
    """Return True if a specifically requested slide/page is restricted for active_role."""
    client = get_client(get_active_token())
    params: dict[str, Any] = {
        "target_slide": int(target_slide),
        "doc_hint": doc_hint or "",
    }
    if active_role:
        params["active_role"] = active_role
    try:
        res = client.rpc("check_restricted_slide_exists", params).execute()
        return bool(res.data)
    except Exception:
        return False


def chat_tables_ready() -> bool:
    """Return True if chat_sessions and chat_messages exist in Supabase."""
    if not is_configured():
        return False
    try:
        client = get_client(get_active_token())
        client.table("chat_sessions").select("id").limit(1).execute()
        return True
    except Exception:
        return False


@_cache_data_safe(ttl=30)
def _cached_fetch_chat_sessions(
    user_email: str,
    role_tier: str,
    limit: int,
    token_key: str,
) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    res = (
        client.table("chat_sessions")
        .select("*")
        .eq("user_email", user_email)
        .eq("role_tier", role_tier)
        .order("updated_at", desc=True)
        .limit(limit)
        .execute()
    )
    return res.data or []


@_cache_data_safe(ttl=30)
def _cached_fetch_chat_messages(session_id: str, token_key: str) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    res = (
        client.table("chat_messages")
        .select("*")
        .eq("session_id", session_id)
        .order("created_at", desc=False)
        .execute()
    )
    return res.data or []


def clear_chat_caches() -> None:
    _cached_fetch_chat_sessions.clear()
    _cached_fetch_chat_messages.clear()


def fetch_chat_sessions(
    user_email: str,
    role_tier: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Fetch chat sessions strictly scoped to (user_email, role_tier) with 30s cache."""
    return [
        dict(r)
        for r in _cached_fetch_chat_sessions(user_email, role_tier, limit, _token_cache_key())
    ]


def create_chat_session(
    user_email: str,
    role_tier: str,
    title: str = "New Chat",
) -> dict[str, Any]:
    """Create a new role-isolated chat session."""
    client = get_client(get_active_token())
    res = (
        client.table("chat_sessions")
        .insert(
            {
                "user_email": user_email,
                "role_tier": role_tier,
                "title": (title or "New Chat")[:80],
            }
        )
        .execute()
    )
    if not res.data:
        raise RuntimeError("Failed to create chat session.")
    clear_chat_caches()
    return res.data[0]


def update_chat_session_title(session_id: str, title: str) -> None:
    """Update a chat session's title and updated_at timestamp."""
    from datetime import datetime, timezone

    client = get_client(get_active_token())
    client.table("chat_sessions").update(
        {
            "title": (title or "New Chat")[:80],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    ).eq("id", session_id).execute()
    clear_chat_caches()


def touch_chat_session(session_id: str) -> None:
    """Bump a chat session's updated_at timestamp."""
    from datetime import datetime, timezone

    client = get_client(get_active_token())
    client.table("chat_sessions").update(
        {"updated_at": datetime.now(timezone.utc).isoformat()}
    ).eq("id", session_id).execute()
    _cached_fetch_chat_sessions.clear()


def fetch_chat_messages(session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Fetch chat messages for a session in chronological order (30s cache)."""
    rows = [dict(r) for r in _cached_fetch_chat_messages(session_id, _token_cache_key())]
    if limit is not None and limit > 0 and len(rows) > limit:
        return rows[-limit:]
    return rows


def insert_chat_message(
    *,
    session_id: str,
    sender: str,
    content: str,
    citations_json: list[dict[str, Any]] | None = None,
    confidence: str | None = None,
    tokens_used: int = 0,
    latency_ms: int = 0,
) -> dict[str, Any]:
    """Persist a single masked user or grounded assistant message to Supabase."""
    client = get_client(get_active_token())
    res = (
        client.table("chat_messages")
        .insert(
            {
                "session_id": session_id,
                "sender": sender,
                "content": content,
                "citations_json": citations_json or [],
                "confidence": confidence,
                "tokens_used": int(tokens_used or 0),
                "latency_ms": int(latency_ms or 0),
            }
        )
        .execute()
    )
    touch_chat_session(session_id)
    clear_chat_caches()
    return res.data[0] if res.data else {}


@_cache_data_safe(ttl=30)
def _cached_fetch_document_chunks(document_id: str, token_key: str) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    res = (
        client.table("document_chunks")
        .select("id, document_id, page_or_slide, section_tag, allowed_roles, content")
        .eq("document_id", document_id)
        .order("page_or_slide")
        .execute()
    )
    return res.data or []


def fetch_document_chunks(document_id: str) -> list[dict[str, Any]]:
    """Fetch chunks for a given document ordered by page/slide."""
    return [dict(r) for r in _cached_fetch_document_chunks(document_id, _token_cache_key())]


@_cache_data_safe(ttl=30)
def _cached_fetch_impact_alerts(status: str | None, token_key: str) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    query = client.table("impact_alerts").select(
        "*, trigger_doc:documents!impact_alerts_trigger_doc_id_fkey(title, version), "
        "affected_doc:documents!impact_alerts_affected_doc_id_fkey(title, version, owner_name)"
    ).order("created_at", desc=True)
    if status:
        query = query.eq("status", status)
    res = query.execute()
    return res.data or []


def clear_alert_caches() -> None:
    _cached_fetch_impact_alerts.clear()


def fetch_impact_alerts(status: str | None = None) -> list[dict[str, Any]]:
    """Fetch Impact Radar alerts joined with trigger & affected doc titles (30s cache)."""
    return [dict(r) for r in _cached_fetch_impact_alerts(status, _token_cache_key())]


def insert_impact_alert(alert: dict[str, Any]) -> dict[str, Any]:
    """Insert a new Impact Radar alert."""
    client = get_client(get_active_token())
    res = client.table("impact_alerts").insert(alert).execute()
    clear_alert_caches()
    return res.data[0] if res.data else alert


def update_impact_alert(alert_id: str, status: str, reviewed_by: str) -> dict[str, Any]:
    """Confirm or dismiss an Impact Radar alert (Human Gate)."""
    from datetime import datetime, timezone

    client = get_client(get_active_token())
    res = (
        client.table("impact_alerts")
        .update(
            {
                "status": status,
                "reviewed_by": reviewed_by,
                "reviewed_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        .eq("id", alert_id)
        .execute()
    )
    clear_alert_caches()
    return res.data[0] if res.data else {}


@_cache_data_safe(ttl=30)
def _cached_fetch_schema_dictionaries(token_key: str) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    res = client.table("schema_dictionaries").select("*").order("created_at", desc=True).execute()
    return res.data or []


def clear_schema_caches() -> None:
    _cached_fetch_schema_dictionaries.clear()


def fetch_schema_dictionaries(role_filter: str | None = None) -> list[dict[str, Any]]:
    """Fetch SchemaLens dictionaries visible to the active role (30s cache)."""
    rows = [dict(r) for r in _cached_fetch_schema_dictionaries(_token_cache_key())]
    if role_filter and role_filter != "Admin":
        rows = [r for r in rows if role_filter in (r.get("allowed_roles") or [])]
    return rows


def insert_schema_dictionary(record: dict[str, Any]) -> dict[str, Any]:
    """Insert a parsed SchemaLens dictionary into Supabase."""
    client = get_client(get_active_token())
    res = client.table("schema_dictionaries").insert(record).execute()
    clear_schema_caches()
    return res.data[0] if res.data else record


def delete_schema_dictionary(schema_id: str, storage_path: str | None = None) -> None:
    """Delete a SchemaLens data dictionary row + storage object and clear cache."""
    clients = [get_client(get_active_token())]
    if get_secret("SUPABASE_SERVICE_ROLE_KEY"):
        try:
            clients.append(get_admin_client())
        except Exception:
            pass
    last_exc: Exception | None = None
    deleted = False
    for cl in clients:
        try:
            if storage_path:
                try:
                    cl.storage.from_(BUCKET_NAME).remove([storage_path])
                except Exception:
                    pass
            cl.table("schema_dictionaries").delete().eq("id", schema_id).execute()
            deleted = True
            break
        except Exception as exc:
            last_exc = exc
    if not deleted and last_exc:
        raise last_exc
    clear_schema_caches()


@_cache_data_safe(ttl=30)
def _cached_fetch_audit_logs(limit: int, token_key: str) -> list[dict[str, Any]]:
    token = None if token_key == "__anon__" else token_key
    client = get_client(token)
    res = client.table("audit_logs").select("*").order("created_at", desc=True).limit(limit).execute()
    return res.data or []


def clear_audit_caches() -> None:
    _cached_fetch_audit_logs.clear()


def insert_audit_log(
    user_email: str,
    user_role: str,
    action_type: str,
    masked_input: str | None = None,
    details: str | None = None,
    latency_ms: int | None = None,
) -> None:
    """Write a zero-PII audit log entry to Supabase."""
    if not is_configured():
        return
    try:
        client = get_client(get_active_token())
        client.table("audit_logs").insert(
            {
                "user_email": user_email,
                "user_role": user_role,
                "action_type": action_type,
                "masked_input": masked_input,
                "details": details,
                "latency_ms": latency_ms,
            }
        ).execute()
        clear_audit_caches()
    except Exception:
        # Never crash the primary user flow on audit write failure
        pass


def fetch_audit_logs(limit: int = 50) -> list[dict[str, Any]]:
    """Fetch recent zero-PII audit logs (30s cache)."""
    return [dict(r) for r in _cached_fetch_audit_logs(limit, _token_cache_key())]


# Convenience aliases
list_documents = fetch_documents
list_alerts = fetch_impact_alerts
list_schemas = fetch_schema_dictionaries
list_chat_sessions = fetch_chat_sessions
list_audit_logs = fetch_audit_logs
