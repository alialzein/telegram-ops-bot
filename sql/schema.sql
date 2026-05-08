-- botpool — Supabase schema
--
-- Paste this into the SQL editor of your Supabase project once.
-- All three tables are required.
--
-- SECURITY NOTE:
-- This demo schema uses broad anon read/write policies so trusted internal
-- laptops can coordinate leases without a central server. Do not expose this
-- Supabase anon key in browser, mobile, or public clients. botpool_registry
-- stores Telegram bot tokens, so treat access to this project as sensitive.
-- For production outside a trusted team, replace these policies with a
-- service-role backend, signed JWT policies, or RPC functions that only expose
-- the exact lease operations needed.

-- ────────────────────────────────────────────────────────────────────────────
-- Bot registry: one row per bot in the pool.
-- ────────────────────────────────────────────────────────────────────────────
create table if not exists public.botpool_registry (
    id                bigserial primary key,
    token             text not null unique,
    owner_name        text not null,
    tg_user_id        bigint not null,
    owner_laptop      text,                            -- preferred laptop_id
    is_active         boolean not null default true,
    created_at        timestamptz not null default now()
);

-- ────────────────────────────────────────────────────────────────────────────
-- Pool status: one row per laptop participating in the pool.
-- Each laptop heartbeats here every 20s.
-- ────────────────────────────────────────────────────────────────────────────
create table if not exists public.botpool_status (
    laptop_id       text primary key,
    label           text,                              -- human-friendly
    healthy         boolean not null default false,
    last_heartbeat  timestamptz not null default now(),
    notes           text,                              -- last error, optional
    updated_at      timestamptz not null default now()
);

-- ────────────────────────────────────────────────────────────────────────────
-- Leases: one active lease per bot. Unique on bot_id.
-- ────────────────────────────────────────────────────────────────────────────
create table if not exists public.botpool_leases (
    id              bigserial primary key,
    bot_id          bigint not null
                       references public.botpool_registry(id) on delete cascade,
    laptop_id       text not null,
    lease_expires   timestamptz not null,
    last_heartbeat  timestamptz not null default now(),
    forced          boolean not null default false,
    created_at      timestamptz not null default now(),
    unique(bot_id)
);

create index if not exists botpool_leases_laptop_idx
    on public.botpool_leases(laptop_id);
create index if not exists botpool_leases_expires_idx
    on public.botpool_leases(lease_expires);

-- ────────────────────────────────────────────────────────────────────────────
-- RLS - intentionally open for trusted internal laptop pools only.
-- ────────────────────────────────────────────────────────────────────────────
alter table public.botpool_registry enable row level security;
alter table public.botpool_status   enable row level security;
alter table public.botpool_leases   enable row level security;

drop policy if exists "anon read"   on public.botpool_registry;
drop policy if exists "anon write"  on public.botpool_registry;
drop policy if exists "anon update" on public.botpool_registry;
drop policy if exists "anon delete" on public.botpool_registry;
create policy "anon read"   on public.botpool_registry for select using (true);
create policy "anon write"  on public.botpool_registry for insert with check (true);
create policy "anon update" on public.botpool_registry for update using (true);
create policy "anon delete" on public.botpool_registry for delete using (true);

drop policy if exists "anon read"   on public.botpool_status;
drop policy if exists "anon write"  on public.botpool_status;
drop policy if exists "anon update" on public.botpool_status;
drop policy if exists "anon delete" on public.botpool_status;
create policy "anon read"   on public.botpool_status for select using (true);
create policy "anon write"  on public.botpool_status for insert with check (true);
create policy "anon update" on public.botpool_status for update using (true);
create policy "anon delete" on public.botpool_status for delete using (true);

drop policy if exists "anon read"   on public.botpool_leases;
drop policy if exists "anon write"  on public.botpool_leases;
drop policy if exists "anon update" on public.botpool_leases;
drop policy if exists "anon delete" on public.botpool_leases;
create policy "anon read"   on public.botpool_leases for select using (true);
create policy "anon write"  on public.botpool_leases for insert with check (true);
create policy "anon update" on public.botpool_leases for update using (true);
create policy "anon delete" on public.botpool_leases for delete using (true);
