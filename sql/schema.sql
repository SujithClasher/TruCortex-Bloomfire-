-- TruCortex + Bloomfire — Complete Supabase Schema, pgvector, RLS & Storage Setup
-- Run this entire script once in Supabase -> SQL Editor.

-- 1. Enable extensions
create extension if not exists vector;
create extension if not exists pgcrypto;

-- 2. Profiles (maps Supabase Auth users to CIBIL roles)
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text unique not null,
  full_name text not null,
  role_tier text not null check (role_tier in ('Operations', 'Product', 'Technical', 'Analytics', 'Sales', 'Admin')),
  department text not null,
  created_at timestamptz default now()
);

-- 3. Documents (metadata pointing to Supabase Storage — never local disk)
create table if not exists public.documents (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  doc_type text not null check (doc_type in ('SOP', 'Product Deck', 'Tech Spec', 'Policy', 'Data Dictionary')),
  product_line text not null,             -- e.g., 'Consumer CIR', 'Commercial CV CMR'
  version text not null,                  -- e.g., 'v5.0', 'v4.2'
  status text not null default 'Approved' check (status in ('Approved', 'Under Review', 'Outdated')),
  source_system text not null default 'Bloomfire',
  storage_path text not null,             -- path inside Supabase Storage bucket 'trucortex-docs'
  file_ext text not null,                 -- 'pptx', 'pdf', 'docx', 'xlsx'
  owner_name text not null,
  allowed_roles text[] not null,          -- e.g., ARRAY['Product','Technical','Sales']
  has_restricted_tags boolean default false,
  created_at timestamptz default now()
);

-- 4. Document Chunks (pgvector 384-dim for BGE-small + section-level RoleShield tags + Hybrid FTS)
create table if not exists public.document_chunks (
  id uuid primary key default gen_random_uuid(),
  document_id uuid not null references public.documents(id) on delete cascade,
  page_or_slide int not null,
  section_tag text default 'GENERAL',     -- 'GENERAL', 'INTERNAL_ALGO', 'BACKEND_API', 'TECH_ONLY'
  allowed_roles text[] not null,          -- computed at ingestion from section_tag
  content text not null,
  embedding vector(384) not null,
  fts tsvector generated always as (to_tsvector('english', content)) stored,
  created_at timestamptz default now()
);

alter table public.document_chunks
  add column if not exists fts tsvector
  generated always as (to_tsvector('english', content)) stored;

create index if not exists idx_chunks_embedding
  on public.document_chunks using hnsw (embedding vector_cosine_ops);

create index if not exists idx_chunks_fts
  on public.document_chunks using gin (fts);

-- 5. Impact & Conflict Radar Alerts (Human Gate workflow)
create table if not exists public.impact_alerts (
  id uuid primary key default gen_random_uuid(),
  trigger_doc_id uuid not null references public.documents(id) on delete cascade,
  affected_doc_id uuid not null references public.documents(id) on delete cascade,
  affected_team text not null,            -- 'Operations', 'Technical', 'Sales'
  severity text not null check (severity in ('Rule Clash', 'Review Needed', 'Outdated Slide')),
  old_excerpt text not null,
  new_excerpt text not null,
  ai_summary text not null,
  status text not null default 'pending' check (status in ('pending', 'confirmed', 'dismissed')),
  reviewed_by text,
  reviewed_at timestamptz,
  created_at timestamptz default now()
);

-- 6. SchemaLens Dictionaries (metadata-only, zero live DB, zero PII)
create table if not exists public.schema_dictionaries (
  id uuid primary key default gen_random_uuid(),
  schema_name text not null,              -- e.g., 'Consumer Bureau Schema'
  vertical text not null,                 -- e.g., 'Consumer Bureau'
  allowed_roles text[] not null,          -- e.g., ARRAY['Analytics','Technical','Product','Admin']
  storage_path text not null,             -- original Excel in Supabase Storage
  metadata_json jsonb not null,           -- parsed tables, columns, PK/FK, cardinality warnings
  owner_name text not null,
  status text not null default 'Approved',
  created_at timestamptz default now()
);

-- 7. Zero-PII Audit Logs
create table if not exists public.audit_logs (
  id uuid primary key default gen_random_uuid(),
  user_email text not null,
  user_role text not null,
  action_type text not null,              -- 'SEARCH', 'PII_MASKED', 'PII_BLOCKED', 'ROLESHIELD_BLOCK', 'ALERT_CONFIRMED', 'SQL_GENERATED'
  masked_input text,                      -- NEVER raw PII
  details text,
  latency_ms int,
  created_at timestamptz default now()
);

-- 8. Helper function to read current user's role
create or replace function public.current_user_role()
returns text language sql stable security definer as $$
  select coalesce(
    (select role_tier from public.profiles where id = auth.uid()),
    'Sales'
  );
$$;

-- 9. Enable Row Level Security (RLS) on all tables
alter table public.profiles enable row level security;
alter table public.documents enable row level security;
alter table public.document_chunks enable row level security;
alter table public.impact_alerts enable row level security;
alter table public.schema_dictionaries enable row level security;
alter table public.audit_logs enable row level security;

-- RLS Policies (drop-if-exists for idempotency)
drop policy if exists "Users read own profile" on public.profiles;
create policy "Users read own profile" on public.profiles
  for select using (auth.uid() = id);

drop policy if exists "Role-gated document read" on public.documents;
create policy "Role-gated document read" on public.documents
  for select using (
    public.current_user_role() = 'Admin'
    or public.current_user_role() = any(allowed_roles)
  );

drop policy if exists "Authenticated document insert" on public.documents;
create policy "Authenticated document insert" on public.documents
  for insert with check (auth.role() = 'authenticated');

drop policy if exists "Role-gated chunk read (RoleShield DB enforcement)" on public.document_chunks;
create policy "Role-gated chunk read (RoleShield DB enforcement)" on public.document_chunks
  for select using (
    public.current_user_role() = 'Admin'
    or public.current_user_role() = any(allowed_roles)
  );

drop policy if exists "Authenticated chunk insert" on public.document_chunks;
create policy "Authenticated chunk insert" on public.document_chunks
  for insert with check (auth.role() = 'authenticated');

drop policy if exists "Authenticated alert read & update" on public.impact_alerts;
create policy "Authenticated alert read & update" on public.impact_alerts
  for all using (auth.role() = 'authenticated');

drop policy if exists "Role-gated schema read" on public.schema_dictionaries;
create policy "Role-gated schema read" on public.schema_dictionaries
  for select using (
    public.current_user_role() = 'Admin'
    or public.current_user_role() = any(allowed_roles)
  );

drop policy if exists "Authenticated schema insert" on public.schema_dictionaries;
create policy "Authenticated schema insert" on public.schema_dictionaries
  for insert with check (auth.role() = 'authenticated');

drop policy if exists "Authenticated audit log insert & read" on public.audit_logs;
create policy "Authenticated audit log insert & read" on public.audit_logs
  for all using (auth.role() = 'authenticated');

-- 10. Pre-Retrieval Role-Filtered Vector Search RPC (RLS-enforced)
create or replace function public.match_documents_rls(
  query_embedding vector(384),
  match_count int default 5,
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
  similarity float
)
language sql stable as $$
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
    1 - (c.embedding <=> query_embedding) as similarity
  from public.document_chunks c
  join public.documents d on d.id = c.document_id
  where (
    coalesce(active_role, public.current_user_role()) = 'Admin'
    or coalesce(active_role, public.current_user_role()) = any(c.allowed_roles)
  )
  order by c.embedding <=> query_embedding
  limit match_count;
$$;

-- 11. Hybrid Search RPC (Role-gated BEFORE ranking + Vector + FTS + Reciprocal Rank Fusion)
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

-- 12. Lightweight RoleShield Restricted Check RPC (returns ONLY boolean)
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

-- 13. Private Storage Bucket + RLS Policies for 'trucortex-docs'
insert into storage.buckets (id, name, public)
values ('trucortex-docs', 'trucortex-docs', false)
on conflict (id) do nothing;

drop policy if exists "Authenticated read trucortex-docs" on storage.objects;
create policy "Authenticated read trucortex-docs" on storage.objects
  for select using (bucket_id = 'trucortex-docs' and auth.role() = 'authenticated');

drop policy if exists "Authenticated insert trucortex-docs" on storage.objects;
create policy "Authenticated insert trucortex-docs" on storage.objects
  for insert with check (bucket_id = 'trucortex-docs' and auth.role() = 'authenticated');

drop policy if exists "Authenticated update trucortex-docs" on storage.objects;
create policy "Authenticated update trucortex-docs" on storage.objects
  for update using (bucket_id = 'trucortex-docs' and auth.role() = 'authenticated');

-- 14. Persistent Zero-PII Multi-Turn Chat Memory (RoleShield isolated)
create table if not exists public.chat_sessions (
  id uuid primary key default gen_random_uuid(),
  user_email text not null,
  role_tier text not null check (role_tier in ('Operations', 'Product', 'Technical', 'Analytics', 'Sales', 'Admin')),
  title text not null default 'New Chat',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create index if not exists idx_chat_sessions_user_role
  on public.chat_sessions (user_email, role_tier, updated_at desc);

create table if not exists public.chat_messages (
  id uuid primary key default gen_random_uuid(),
  session_id uuid not null references public.chat_sessions(id) on delete cascade,
  sender text not null check (sender in ('user', 'assistant')),
  content text not null,
  citations_json jsonb not null default '[]'::jsonb,
  confidence text,
  tokens_used int not null default 0,
  latency_ms int default 0,
  created_at timestamptz default now()
);

create index if not exists idx_chat_messages_session_created
  on public.chat_messages (session_id, created_at asc);

alter table public.chat_sessions enable row level security;
alter table public.chat_messages enable row level security;

drop policy if exists "Role-isolated chat_sessions access" on public.chat_sessions;
create policy "Role-isolated chat_sessions access" on public.chat_sessions
  for all using (
    auth.role() = 'authenticated'
    and (
      public.current_user_role() = 'Admin'
      or role_tier = public.current_user_role()
    )
  )
  with check (
    auth.role() = 'authenticated'
    and (
      public.current_user_role() = 'Admin'
      or role_tier = public.current_user_role()
    )
  );

drop policy if exists "Role-isolated chat_messages access" on public.chat_messages;
create policy "Role-isolated chat_messages access" on public.chat_messages
  for all using (
    exists (
      select 1 from public.chat_sessions s
      where s.id = session_id
        and (
          public.current_user_role() = 'Admin'
          or s.role_tier = public.current_user_role()
        )
    )
  )
  with check (
    exists (
      select 1 from public.chat_sessions s
      where s.id = session_id
        and (
          public.current_user_role() = 'Admin'
          or s.role_tier = public.current_user_role()
        )
    )
  );

create or replace function public.check_restricted_slide_exists(
  target_slide int,
  doc_hint text default '',
  active_role text default null
)
returns boolean
language sql stable security definer
set search_path = public
as $$
  with eff_role as (
    select coalesce(active_role, public.current_user_role()) as role_val
  )
  select exists (
    select 1
    from public.document_chunks c
    join public.documents d on d.id = c.document_id
    cross join eff_role r
    where c.page_or_slide = target_slide
      and r.role_val <> 'Admin'
      and not (r.role_val = any(c.allowed_roles))
      and (
        coalesce(trim(doc_hint), '') = ''
        or position(lower(d.title) in lower(doc_hint)) > 0
        or position(lower(d.product_line) in lower(doc_hint)) > 0
        or exists (
          select 1
          from unnest(regexp_split_to_array(lower(d.title), '\s+')) as tok
          where length(tok) >= 3 and position(tok in lower(doc_hint)) > 0
        )
      )
  );
$$;
