-- Migration: Persistent Zero-PII Multi-Turn Chat Memory + Slide-Level RoleShield Check
-- Run this idempotent migration once in Supabase -> SQL Editor.

-- 1. Chat Sessions (strictly scoped to user_email + role_tier)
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

-- 2. Chat Messages (Zero-PII: stores only GuardLLM-masked inputs and grounded replies)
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

-- 3. Enable RLS with RoleShield Cross-Role Isolation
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

-- 4. Slide/Page-Level RoleShield Check RPC (returns ONLY boolean, never chunk text)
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
