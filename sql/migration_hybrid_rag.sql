-- Migration: Hybrid Search (pgvector + Full-Text RRF + RLS) & RoleShield Restricted Check
-- Run this idempotent migration once in Supabase -> SQL Editor.

-- 1. Add generated tsvector column + GIN index for exact CIBIL acronym & version keyword search
alter table public.document_chunks
  add column if not exists fts tsvector
  generated always as (to_tsvector('english', content)) stored;

create index if not exists idx_chunks_fts
  on public.document_chunks using gin (fts);

-- 2. Hybrid Search RPC: Role-gated BEFORE ranking + Vector + FTS + Reciprocal Rank Fusion (RRF)
create or replace function public.match_documents_hybrid_rls(
  query_text text,
  query_embedding vector(384),
  match_count int default 6,
  active_role text default null
)
returns table (
  chunk_id uuid,
  document_id uuid,
  doc_title text,
  doc_version text,
  doc_status text,
  owner_name text,
  page_or_slide int,
  section_tag text,
  content text,
  similarity float,
  rrf_score float
)
language sql stable as $$
  with permitted as (
    select
      c.id as chunk_id,
      d.id as document_id,
      d.title as doc_title,
      d.version as doc_version,
      d.status as doc_status,
      d.owner_name,
      c.page_or_slide,
      c.section_tag,
      c.content,
      c.embedding,
      c.fts,
      (1 - (c.embedding <=> query_embedding))::float as similarity
    from public.document_chunks c
    join public.documents d on d.id = c.document_id
    where (
      coalesce(active_role, public.current_user_role()) = 'Admin'
      or coalesce(active_role, public.current_user_role()) = any(c.allowed_roles)
    )
  ),
  vec_ranked as (
    select
      chunk_id,
      row_number() over (order by embedding <=> query_embedding) as rank_vec
    from permitted
    order by embedding <=> query_embedding
    limit 15
  ),
  fts_ranked as (
    select
      chunk_id,
      row_number() over (
        order by ts_rank_cd(fts, websearch_to_tsquery('english', coalesce(query_text, ''))) desc
      ) as rank_fts
    from permitted
    where coalesce(trim(query_text), '') <> ''
      and fts @@ websearch_to_tsquery('english', query_text)
    order by ts_rank_cd(fts, websearch_to_tsquery('english', query_text)) desc
    limit 15
  ),
  combined as (
    select
      p.chunk_id,
      p.document_id,
      p.doc_title,
      p.doc_version,
      p.doc_status,
      p.owner_name,
      p.page_or_slide,
      p.section_tag,
      p.content,
      p.similarity,
      (
        coalesce(1.0 / (60.0 + v.rank_vec), 0.0) +
        coalesce(1.0 / (60.0 + f.rank_fts), 0.0)
      )::float as rrf_score
    from permitted p
    left join vec_ranked v on v.chunk_id = p.chunk_id
    left join fts_ranked f on f.chunk_id = p.chunk_id
    where v.chunk_id is not null or f.chunk_id is not null
  )
  select
    chunk_id,
    document_id,
    doc_title,
    doc_version,
    doc_status,
    owner_name,
    page_or_slide,
    section_tag,
    content,
    similarity,
    rrf_score
  from combined
  order by rrf_score desc, similarity desc
  limit match_count;
$$;

-- 3. Lightweight RoleShield Check RPC: returns ONLY boolean (never chunk text)
create or replace function public.check_restricted_match_exists(
  query_embedding vector(384),
  active_role text default null
)
returns boolean
language sql stable security definer
set search_path = public
as $$
  with eff_role as (
    select coalesce(active_role, public.current_user_role()) as role_val
  ),
  scores as (
    select
      max(case when r.role_val <> 'Admin' and not (r.role_val = any(c.allowed_roles))
          then (1 - (c.embedding <=> query_embedding)) end) as max_restricted_sim,
      max(case when r.role_val = 'Admin' or (r.role_val = any(c.allowed_roles))
          then (1 - (c.embedding <=> query_embedding)) end) as max_permitted_sim
    from public.document_chunks c, eff_role r
  )
  select coalesce(max_restricted_sim, 0.0) >= 0.62
     and (coalesce(max_restricted_sim, 0.0) - coalesce(max_permitted_sim, 0.0)) >= 0.045
  from scores;
$$;
