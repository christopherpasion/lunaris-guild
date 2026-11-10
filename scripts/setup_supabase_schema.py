import os
from pathlib import Path
from urllib.parse import urlsplit
import psycopg2
from dotenv import load_dotenv

def _load_sql_migration(filename: str) -> str:
    mig_file = Path(__file__).resolve().parent / "migrations" / filename
    lines = []
    for line in mig_file.read_text(encoding="utf-8").splitlines():
        if line.strip().upper() in ("BEGIN;", "COMMIT;"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _load_portal_auth_migration_sql() -> str:
    return _load_sql_migration("05_auth_schema_and_atomic_otp_rpcs.sql")


def _load_guild_uniqueness_migration_sql() -> str:
    return _load_sql_migration("07_guilds_uniqueness_and_member_constraints.sql")


def _load_rls_consolidation_migration_sql() -> str:
    return _load_sql_migration("08_consolidate_rls_and_guild_scope.sql")

_CORE_SCHEMA_SQL = """
create extension if not exists "pgcrypto";

-- Idempotent Enum Creation
do $$ begin
  create type public.member_status as enum ('Active', 'Inactive', 'Retired');
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.guild_rank as enum ('Guild Leader', 'Officer', 'Core', 'Member', 'Trial', 'Leadership');
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.attendance_status as enum ('RSVP', 'Confirmed', 'Late', 'Excused', 'Unavailable', 'No Show', 'AFK', 'Undecided');
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.event_type as enum ('Guild League', 'Emperium Overrun', 'WoE', 'Raid', 'PvP');
exception when duplicate_object then null; end $$;

-- Guilds
create table if not exists public.guilds (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  server_name text,
  created_at timestamptz not null default now()
);

-- Profiles
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  guild_id uuid references public.guilds(id) on delete set null,
  discord_id text unique,
  display_name text,
  role guild_rank not null default 'Member',
  created_at timestamptz not null default now()
);

-- Members
create table if not exists public.members (
  id uuid primary key default gen_random_uuid(),
  guild_id uuid not null references public.guilds(id) on delete cascade,
  profile_id uuid references public.profiles(id) on delete set null,
  ign text not null,
  previous_igns text[] not null default '{}',
  discord_name text,
  discord_id text,
  main_class text not null,
  secondary_class text,
  build_type text,
  join_date date,
  rank guild_rank not null default 'Member',
  status member_status not null default 'Active',
  main_team_assignment text default 'Bench',
  notes text default '',
  tags text[] not null default '{}',
  role text not null default 'DPS',
  attendance_score numeric(5,2) not null default 0,
  auction_allocation_score numeric(5,2) not null default 0,
  performance_score numeric(5,2) not null default 0,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (guild_id, ign)
);

-- Member Stats
create table if not exists public.member_stats (
  id uuid primary key default gen_random_uuid(),
  member_id uuid not null references public.members(id) on delete cascade,
  stats jsonb not null default '{}',
  source text default 'manual',
  captured_at timestamptz not null default now()
);

-- Class Benchmarks
create table if not exists public.class_benchmarks (
  id uuid primary key default gen_random_uuid(),
  guild_id uuid not null references public.guilds(id) on delete cascade,
  class_name text not null,
  build_type text not null,
  role text not null,
  requirements jsonb not null default '[]',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (guild_id, class_name, build_type)
);

-- Events
create table if not exists public.events (
  id uuid primary key default gen_random_uuid(),
  guild_id uuid not null references public.guilds(id) on delete cascade,
  name text not null,
  type event_type not null,
  starts_at timestamptz not null,
  team_size integer not null default 40,
  party_count integer not null default 8,
  attendance_requirement numeric(5,2) not null default 80,
  created_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now()
);

-- Attendance
create table if not exists public.attendance (
  id uuid primary key default gen_random_uuid(),
  event_id uuid not null references public.events(id) on delete cascade,
  member_id uuid not null references public.members(id) on delete cascade,
  status attendance_status not null default 'RSVP',
  note text default '',
  penalty numeric(6,2) not null default 0,
  updated_by uuid references public.profiles(id) on delete set null,
  updated_at timestamptz not null default now(),
  unique (event_id, member_id)
);

-- Rosters
create table if not exists public.rosters (
  id uuid primary key default gen_random_uuid(),
  event_id uuid not null references public.events(id) on delete cascade,
  name text not null,
  is_approved boolean not null default false,
  generated_meta jsonb not null default '{}',
  created_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now()
);

-- Roster Slots
create table if not exists public.roster_slots (
  id uuid primary key default gen_random_uuid(),
  roster_id uuid not null references public.rosters(id) on delete cascade,
  raid_name text not null,
  party_number integer not null,
  slot_number integer not null,
  required_role text not null,
  member_id uuid references public.members(id) on delete set null,
  assigned_role text,
  locked boolean not null default false,
  score numeric(6,2),
  unique (roster_id, raid_name, party_number, slot_number)
);

-- Auction Events
create table if not exists public.auction_events (
  id uuid primary key default gen_random_uuid(),
  guild_id uuid not null references public.guilds(id) on delete cascade,
  event_id uuid references public.events(id) on delete set null,
  name text not null,
  rules jsonb not null default '{}',
  created_at timestamptz not null default now()
);

-- Auction Items
create table if not exists public.auction_items (
  id uuid primary key default gen_random_uuid(),
  auction_event_id uuid not null references public.auction_events(id) on delete cascade,
  name text not null,
  category text not null,
  quantity integer not null default 1,
  priority_classes text[] not null default '{}',
  min_bid integer not null default 0,
  max_bid integer,
  per_member_limit integer not null default 1,
  event_restriction text
);

-- Bids
create table if not exists public.bids (
  id uuid primary key default gen_random_uuid(),
  auction_item_id uuid not null references public.auction_items(id) on delete cascade,
  member_id uuid not null references public.members(id) on delete cascade,
  bid_amount integer not null,
  result text not null default 'Pending',
  created_at timestamptz not null default now(),
  unique (auction_item_id, member_id)
);

-- Allocations
create table if not exists public.allocations (
  id uuid primary key default gen_random_uuid(),
  auction_item_id uuid references public.auction_items(id) on delete set null,
  event_id uuid references public.events(id) on delete set null,
  member_id uuid not null references public.members(id) on delete cascade,
  item_name text not null,
  value integer not null default 0,
  allocated_at timestamptz not null default now(),
  created_by uuid references public.profiles(id) on delete set null
);

-- Auction Requests (FIFO Queue)
create table if not exists public.auction_requests (
  id uuid primary key default gen_random_uuid(),
  request_id text unique not null,
  ign text not null,
  category text not null,
  item text not null,
  canonical_item text not null,
  unit_label text not null,
  status text not null default 'Pending',
  message_link text default '',
  sheet_timestamp text default '',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

-- Audit Logs
create table if not exists public.audit_logs (
  id uuid primary key default gen_random_uuid(),
  guild_id uuid references public.guilds(id) on delete cascade,
  actor_id uuid references public.profiles(id) on delete set null,
  action text not null,
  entity_type text not null,
  entity_id uuid,
  before_state jsonb,
  after_state jsonb,
  created_at timestamptz not null default now()
);

-- Enable Row Level Security
alter table public.guilds enable row level security;
alter table public.profiles enable row level security;
alter table public.members enable row level security;
alter table public.member_stats enable row level security;
alter table public.class_benchmarks enable row level security;
alter table public.events enable row level security;
alter table public.attendance enable row level security;
alter table public.rosters enable row level security;
alter table public.roster_slots enable row level security;
alter table public.auction_events enable row level security;
alter table public.auction_items enable row level security;
alter table public.bids enable row level security;
alter table public.allocations enable row level security;
alter table public.auction_requests enable row level security;
alter table public.audit_logs enable row level security;

-- Helper Functions
create or replace function public.current_guild_id()
returns uuid language sql stable as $$
  select guild_id from public.profiles where id = auth.uid()
$$;

create or replace function public.current_guild_rank()
returns guild_rank language sql stable as $$
  select role from public.profiles where id = auth.uid()
$$;

create or replace function public.is_officer()
returns boolean language sql stable as $$
  select coalesce(public.current_guild_rank() in ('Guild Leader', 'Officer', 'Leadership'), false)
$$;

-- RLS Policies (Read accessible to authenticated and service_role; mutations restricted to officers/service role)
drop policy if exists "Anyone can read guilds" on public.guilds;
drop policy if exists "Authenticated users can read guilds" on public.guilds;
create policy "Authenticated users can read guilds" on public.guilds
for select to authenticated, service_role
using (auth.role() = 'service_role' or id = public.current_guild_id());

drop policy if exists "Users can read own profile" on public.profiles;
create policy "Users can read own profile" on public.profiles
for select to authenticated, service_role
using (id = auth.uid() or auth.role() = 'service_role');

drop policy if exists "Service role manages profiles" on public.profiles;
create policy "Service role manages profiles" on public.profiles
for all to service_role
using (true)
with check (true);

drop policy if exists "Anyone can read members" on public.members;
drop policy if exists "Authenticated users can read members" on public.members;
create policy "Authenticated users can read members" on public.members
for select to authenticated, service_role
using (auth.role() = 'service_role' or guild_id = public.current_guild_id());

drop policy if exists "Officers manage members" on public.members;
create policy "Officers manage members" on public.members
for all to authenticated, service_role
using (auth.role() = 'service_role' or (public.is_officer() and guild_id = public.current_guild_id()))
with check (auth.role() = 'service_role' or (public.is_officer() and guild_id = public.current_guild_id()));

drop policy if exists "Anyone can read member stats" on public.member_stats;
drop policy if exists "Authenticated users can read member stats" on public.member_stats;
create policy "Authenticated users can read member stats" on public.member_stats
for select to authenticated, service_role
using (auth.role() = 'service_role' or exists (select 1 from public.members m where m.id = member_stats.member_id and m.guild_id = public.current_guild_id()));

drop policy if exists "Anyone can read benchmarks" on public.class_benchmarks;
drop policy if exists "Authenticated users can read benchmarks" on public.class_benchmarks;
create policy "Authenticated users can read benchmarks" on public.class_benchmarks
for select to authenticated, service_role
using (auth.role() = 'service_role' or guild_id = public.current_guild_id());

drop policy if exists "Officers manage benchmarks" on public.class_benchmarks;
create policy "Officers manage benchmarks" on public.class_benchmarks
for all to authenticated, service_role
using (auth.role() = 'service_role' or (public.is_officer() and guild_id = public.current_guild_id()))
with check (auth.role() = 'service_role' or (public.is_officer() and guild_id = public.current_guild_id()));

drop policy if exists "Anyone can read events" on public.events;
drop policy if exists "Authenticated users can read events" on public.events;
create policy "Authenticated users can read events" on public.events
for select to authenticated, service_role
using (auth.role() = 'service_role' or guild_id = public.current_guild_id());

drop policy if exists "Officers manage events" on public.events;
create policy "Officers manage events" on public.events
for all to authenticated, service_role
using (auth.role() = 'service_role' or (public.is_officer() and guild_id = public.current_guild_id()))
with check (auth.role() = 'service_role' or (public.is_officer() and guild_id = public.current_guild_id()));

drop policy if exists "Anyone can read attendance" on public.attendance;
drop policy if exists "Authenticated users can read attendance" on public.attendance;
create policy "Authenticated users can read attendance" on public.attendance for select to authenticated, service_role using (true);

drop policy if exists "Anyone can read rosters" on public.rosters;
drop policy if exists "Authenticated users can read rosters" on public.rosters;
create policy "Authenticated users can read rosters" on public.rosters for select to authenticated, service_role using (true);

drop policy if exists "Anyone can read roster slots" on public.roster_slots;
drop policy if exists "Authenticated users can read roster slots" on public.roster_slots;
create policy "Authenticated users can read roster slots" on public.roster_slots for select to authenticated, service_role using (true);

drop policy if exists "Anyone can read auction events" on public.auction_events;
drop policy if exists "Authenticated users can read auction events" on public.auction_events;
create policy "Authenticated users can read auction events" on public.auction_events for select to authenticated, service_role using (true);

drop policy if exists "Anyone can read auction items" on public.auction_items;
drop policy if exists "Authenticated users can read auction items" on public.auction_items;
create policy "Authenticated users can read auction items" on public.auction_items for select to authenticated, service_role using (true);

drop policy if exists "Anyone can read allocations" on public.allocations;
drop policy if exists "Authenticated users can read allocations" on public.allocations;
create policy "Authenticated users can read allocations" on public.allocations for select to authenticated, service_role using (true);

revoke all on public.auction_requests from anon;
revoke insert, update, delete, truncate on public.auction_requests from authenticated;
grant select on public.auction_requests to authenticated;
grant all on public.auction_requests to service_role;

drop policy if exists "Anyone can read auction requests" on public.auction_requests;
drop policy if exists "Service can manage auction requests" on public.auction_requests;
drop policy if exists "Authenticated users can read auction requests" on public.auction_requests;
create policy "Authenticated users can read auction requests" on public.auction_requests
for select to authenticated, service_role
using (true);

drop policy if exists "Service role manages auction requests" on public.auction_requests;
create policy "Service role manages auction requests" on public.auction_requests
for all to service_role
using (true)
with check (true);


-- Performance Indexes
create index if not exists members_guild_class_idx on public.members (guild_id, main_class);
create index if not exists members_guild_status_idx on public.members (guild_id, status);
create index if not exists attendance_event_idx on public.attendance (event_id, status);
create index if not exists roster_slots_roster_idx on public.roster_slots (roster_id, raid_name, party_number);
create index if not exists allocations_member_idx on public.allocations (member_id, allocated_at desc);
create index if not exists idx_auction_req_status on public.auction_requests (status);
create index if not exists idx_auction_req_cat on public.auction_requests (category);
create index if not exists idx_auction_req_item on public.auction_requests (canonical_item);
create index if not exists idx_auction_req_ign on public.auction_requests (ign);
"""

SCHEMA_SQL = (
    _CORE_SCHEMA_SQL
    + "\n"
    + _load_guild_uniqueness_migration_sql()
    + "\n"
    + _load_rls_consolidation_migration_sql()
    + "\n"
    + _load_portal_auth_migration_sql()
)


def execute_migration_file(conn, filename: str) -> None:
    """Executes a single migration file in its own transaction and commits it immediately.
    
    This ensures that DDL statements like ALTER TYPE ... ADD VALUE commit before dependent
    functions, expressions, or migrations are executed (preventing PostgreSQL error 55P04).
    """
    sql = _load_sql_migration(filename)
    cur = conn.cursor()
    try:
        cur.execute(sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def get_staged_migrations() -> list[str]:
    """Returns the deterministic ordered list of staged migrations."""
    return [
        "09_atomic_roster_and_member_rpcs.sql",
        "10_atomic_auction_and_absence_rpcs.sql",
        "11_atomic_roster_save_rpc.sql",
        "12_atomic_auction_and_telemetry.sql",
        "13a_extend_attendance_status_enum.sql",
        "13b_atomic_attendance_batch_rpc.sql",
    ]


def setup_schema(dry_run: bool = True):
    load_dotenv()
    db_url = (os.getenv("DATABASE_URL") or "").strip()
    if db_url:
        parsed = urlsplit(db_url)
        print(f"Connecting to {parsed.hostname or 'unknown'}:{parsed.port or 5432}...")
        conn = psycopg2.connect(db_url, connect_timeout=10)
    else:
        db_host = (os.getenv("SUPABASE_DB_HOST") or "").strip()
        db_port = int(os.getenv("SUPABASE_DB_PORT", "5432"))
        db_user = (os.getenv("SUPABASE_DB_USER") or "").strip()
        db_pass = (os.getenv("SUPABASE_DB_PASS") or "").strip()
        db_name = (os.getenv("SUPABASE_DB_NAME") or "postgres").strip()
        if not db_host or not db_user or not db_pass:
            raise ValueError(
                "DATABASE_URL or (SUPABASE_DB_HOST, SUPABASE_DB_USER, SUPABASE_DB_PASS) environment variables must be set."
            )
        print(f"Connecting to {db_host}:{db_port}...")
        conn = psycopg2.connect(
            host=db_host,
            port=db_port,
            user=db_user,
            password=db_pass,
            dbname=db_name,
            connect_timeout=10,
        )

    conn.autocommit = False
    cur = conn.cursor()
    try:
        if dry_run:
            print("🛡️ [DRY-RUN] Simulation mode active. Skipping execution of unified Supabase schema.")
            return

        print("Executing unified Supabase schema...")
        cur.execute(SCHEMA_SQL)
        conn.commit()
        print("Schema applied successfully!")

        cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name"
        )
        tables = [r[0] for r in cur.fetchall()]
        print(f"Verified {len(tables)} tables in public schema:")
        for t in tables:
            print(f"  • {t}")
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Set up unified Supabase PostgreSQL schema")
    parser.add_argument("--apply", action="store_true", help="Apply schema DDL to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate schema setup without executing DDL")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        print("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    setup_schema(dry_run=dry_run)
