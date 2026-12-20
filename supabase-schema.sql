-- GrowBuddy Supabase Schema
-- Dieses SQL im Supabase Dashboard unter SQL Editor ausführen.

-- ─── GROWS ─────────────────────────────────────────────────────────────

create table if not exists grows (
  id uuid primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  name text not null default '',
  strain text not null,
  strain_type text not null check (strain_type in ('auto', 'photo')),
  medium text not null,
  space text not null,
  feedline_id text not null,
  light_info text not null default '',
  plant_count int not null default 1,
  status text not null default 'active' check (status in ('active', 'harvested', 'abandoned')),
  started_at timestamptz not null default now(),
  harvested_at timestamptz,
  yield_g real,
  grow_score real,
  notes text not null default '',
  system text default 'topf' check (system in ('topf', 'autopot', 'dwc', 'rdwc')),
  coco_perlite_ratio int,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- Migration für bestehende DBs (idempotent):
alter table grows add column if not exists system text default 'topf' check (system in ('topf', 'autopot', 'dwc', 'rdwc'));
alter table grows add column if not exists coco_perlite_ratio int;

-- ─── CHECKINS ──────────────────────────────────────────────────────────

create table if not exists checkins (
  id uuid primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  grow_id uuid not null references grows(id) on delete cascade,
  phase text not null,
  week int not null default 1,
  day int not null default 1,
  temp real,
  rh real,
  vpd real,
  ec_measured real,
  ph_measured real,
  watered boolean not null default false,
  nutrients_given boolean not null default false,
  water_ml real,
  nutrient_ml real,
  training text,
  notes text not null default '',
  has_photo boolean not null default false,
  photo_url text,
  photo_urls text[] not null default '{}',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- Migration für existierende DB (idempotent):
alter table checkins add column if not exists photo_url text;
alter table checkins add column if not exists photo_urls text[] not null default '{}';
alter table checkins add column if not exists water_ml real;
alter table checkins add column if not exists nutrient_ml real;
alter table checkins add column if not exists updated_at timestamptz not null default now();

-- ─── RLS (Row Level Security) ──────────────────────────────────────────

alter table grows enable row level security;
alter table checkins enable row level security;

-- User sieht nur eigene Grows (idempotent — drop+recreate)
drop policy if exists "Users see own grows" on grows;
create policy "Users see own grows" on grows
  for select using (auth.uid() = user_id);

drop policy if exists "Users insert own grows" on grows;
create policy "Users insert own grows" on grows
  for insert with check (auth.uid() = user_id);

drop policy if exists "Users update own grows" on grows;
create policy "Users update own grows" on grows
  for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users delete own grows" on grows;
create policy "Users delete own grows" on grows
  for delete using (auth.uid() = user_id);

-- User sieht nur eigene Check-ins
drop policy if exists "Users see own checkins" on checkins;
create policy "Users see own checkins" on checkins
  for select using (auth.uid() = user_id);

-- Hardening (RLS_AUDIT F2): grow_id muss zum eigenen User gehören
drop policy if exists "Users insert own checkins" on checkins;
create policy "Users insert own checkins" on checkins
  for insert with check (
    auth.uid() = user_id
    and exists (select 1 from grows g where g.id = grow_id and g.user_id = auth.uid())
  );

drop policy if exists "Users update own checkins" on checkins;
create policy "Users update own checkins" on checkins
  for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users delete own checkins" on checkins;
create policy "Users delete own checkins" on checkins
  for delete using (auth.uid() = user_id);

-- ─── INDEXES ───────────────────────────────────────────────────────────

create index if not exists idx_grows_user on grows(user_id);
create index if not exists idx_checkins_user on checkins(user_id);
create index if not exists idx_checkins_grow on checkins(grow_id);
create index if not exists idx_checkins_created on checkins(grow_id, created_at desc);

-- ─── STORAGE: Check-in Photos Bucket ───────────────────────────────────
-- Im Supabase Dashboard unter Storage manuell erstellen oder via SQL:

insert into storage.buckets (id, name, public)
values ('checkin-photos', 'checkin-photos', false)
on conflict (id) do nothing;

-- RLS für Storage: User darf nur eigene Fotos lesen/schreiben (Pfad: {userId}/{checkinId}.jpg)
drop policy if exists "Users upload own photos" on storage.objects;
create policy "Users upload own photos"
  on storage.objects for insert to authenticated
  with check (bucket_id = 'checkin-photos' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "Users read own photos" on storage.objects;
create policy "Users read own photos"
  on storage.objects for select to authenticated
  using (bucket_id = 'checkin-photos' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "Users update own photos" on storage.objects;
create policy "Users update own photos"
  on storage.objects for update to authenticated
  using (bucket_id = 'checkin-photos' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "Users delete own photos" on storage.objects;
create policy "Users delete own photos"
  on storage.objects for delete to authenticated
  using (bucket_id = 'checkin-photos' and (storage.foldername(name))[1] = auth.uid()::text);

-- ─── DSGVO: Account-Komplettlöschung ───────────────────────────────────
-- Client-side löscht checkins/grows/storage; dieser RPC entfernt auth.users.
-- security definer, damit der User seinen eigenen auth-Eintrag löschen kann.

create or replace function public.delete_my_account()
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  uid uuid := auth.uid();
begin
  if uid is null then
    raise exception 'not authenticated';
  end if;
  -- Cascade-Deletes greifen über FK auf grows/checkins
  delete from auth.users where id = uid;
end;
$$;

revoke all on function public.delete_my_account() from public;
grant execute on function public.delete_my_account() to authenticated;

-- ─── PHASE 2: PROFILES + COMMUNITY ─────────────────────────────────────

create table if not exists profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  username text unique not null,
  bio text not null default '',
  avatar_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table profiles enable row level security;

drop policy if exists "Profiles public read" on profiles;
create policy "Profiles public read" on profiles
  for select to authenticated, anon
  using (true);

drop policy if exists "Profiles update own" on profiles;
create policy "Profiles update own" on profiles
  for update using (auth.uid() = id) with check (auth.uid() = id);

drop policy if exists "Profiles insert own" on profiles;
create policy "Profiles insert own" on profiles
  for insert with check (auth.uid() = id);

-- is_public Flags für Feed
alter table grows add column if not exists is_public boolean not null default false;
alter table checkins add column if not exists is_public boolean not null default false;

-- RLS-Hardening: Public-Rows zusätzlich sichtbar
drop policy if exists "Public grows readable" on grows;
create policy "Public grows readable" on grows
  for select to authenticated, anon
  using (is_public = true);

drop policy if exists "Public checkins readable" on checkins;
create policy "Public checkins readable" on checkins
  for select to authenticated, anon
  using (is_public = true);

-- Auto-Profile bei Signup (Username = "GreenThumb" + 4 Zufallsziffern)
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  base_name text := 'GreenThumb';
  candidate text;
  attempts int := 0;
begin
  loop
    candidate := base_name || (floor(random() * 9000 + 1000)::int)::text;
    begin
      insert into profiles (id, username) values (new.id, candidate);
      exit;
    exception when unique_violation then
      attempts := attempts + 1;
      if attempts > 8 then
        candidate := base_name || extract(epoch from now())::bigint::text;
        insert into profiles (id, username) values (new.id, candidate);
        exit;
      end if;
    end;
  end loop;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- Backfill für Bestands-User (idempotent)
insert into profiles (id, username)
  select u.id, 'GreenThumb' || (floor(random() * 9000 + 1000)::int)::text
  from auth.users u
  where not exists (select 1 from profiles p where p.id = u.id)
on conflict (id) do nothing;

create index if not exists idx_profiles_username on profiles(username);
create index if not exists idx_grows_public on grows(is_public, created_at desc) where is_public = true;
create index if not exists idx_checkins_public on checkins(is_public, created_at desc) where is_public = true;

-- Phase 2 Beta: Check-in Likes
create table if not exists checkin_likes (
  user_id uuid not null references auth.users(id) on delete cascade,
  checkin_id uuid not null references checkins(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, checkin_id)
);
alter table checkin_likes enable row level security;

drop policy if exists "Likes public read" on checkin_likes;
create policy "Likes public read" on checkin_likes
  for select to authenticated, anon
  using (true);

drop policy if exists "Likes own insert" on checkin_likes;
create policy "Likes own insert" on checkin_likes
  for insert with check (auth.uid() = user_id);

drop policy if exists "Likes own delete" on checkin_likes;
create policy "Likes own delete" on checkin_likes
  for delete using (auth.uid() = user_id);

create index if not exists idx_likes_checkin on checkin_likes(checkin_id);

-- Phase 2 Beta: Follows
create table if not exists follows (
  follower_id uuid not null references auth.users(id) on delete cascade,
  followee_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (follower_id, followee_id),
  check (follower_id <> followee_id)
);
alter table follows enable row level security;

drop policy if exists "Follows public read" on follows;
create policy "Follows public read" on follows
  for select to authenticated, anon
  using (true);

drop policy if exists "Follows own insert" on follows;
create policy "Follows own insert" on follows
  for insert with check (auth.uid() = follower_id);

drop policy if exists "Follows own delete" on follows;
create policy "Follows own delete" on follows
  for delete using (auth.uid() = follower_id);

create index if not exists idx_follows_follower on follows(follower_id);
create index if not exists idx_follows_followee on follows(followee_id);

-- Phase 2 Beta: Reports (Moderation, einfach)
create table if not exists reports (
  id uuid primary key default gen_random_uuid(),
  reporter_id uuid not null references auth.users(id) on delete cascade,
  checkin_id uuid references checkins(id) on delete cascade,
  reason text not null,
  details text,
  created_at timestamptz not null default now()
);
alter table reports enable row level security;

drop policy if exists "Reports own insert" on reports;
create policy "Reports own insert" on reports
  for insert with check (auth.uid() = reporter_id);

drop policy if exists "Reports own read" on reports;
create policy "Reports own read" on reports
  for select using (auth.uid() = reporter_id);

create index if not exists idx_reports_checkin on reports(checkin_id);

-- ─── 2026-05-05 Migration: nutrient_ml + water_ml als real (war fälschlich integer) ───
alter table checkins alter column nutrient_ml type real using nutrient_ml::real;
alter table checkins alter column water_ml type real using water_ml::real;

-- ─── GERÄTE-RELAY (v1.4.23): Raspberry-Pi-Bridge ↔ App ─────────────────
-- Ein Pi neben dem Zelt spricht per Bluetooth mit Lampe/Lüfter und tauscht
-- Status, Messwerte und Befehle über diese Tabellen mit der App aus.
-- Zugriff NUR über die Funktionen unten (security definer). Die Tabellen
-- selbst sind für anon/authenticated gesperrt (RLS an, keine Policies).
-- Block ist idempotent und kann erneut ausgeführt werden.

create table if not exists device_bridges (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references auth.users(id) on delete cascade,  -- NULL bis gekoppelt
  name text not null default 'Zelt',
  token_hash text not null unique,   -- sha256(Token) hex; das Token bleibt auf dem Pi
  pair_code text,                    -- 8 Zeichen, einmalig, gültig bis pair_expires
  pair_expires timestamptz,
  grow_id uuid,                      -- optional zugeordneter Grow (kein FK: lokal-first)
  last_seen timestamptz,
  watch_until timestamptz,           -- App schaut zu → Bridge fragt häufiger nach
  pause_until timestamptz,           -- Bluetooth freigegeben (z. B. für Mars Legacy)
  info jsonb not null default '{}',
  created_at timestamptz not null default now()
);

create table if not exists device_state (
  bridge_id uuid not null references device_bridges(id) on delete cascade,
  device_key text not null,
  kind text not null check (kind in ('lamp', 'fan')),
  name text not null default '',
  state jsonb not null default '{}',
  updated_at timestamptz not null default now(),
  primary key (bridge_id, device_key)
);

-- 5-Minuten-Mittel je Bridge (= je Zelt)
create table if not exists device_readings (
  bridge_id uuid not null references device_bridges(id) on delete cascade,
  t timestamptz not null,
  temp_c real,
  rh real,
  fan_pct smallint,
  fan_rpm integer,
  lamp_pct smallint,
  lamp_on boolean,
  primary key (bridge_id, t)
);

create table if not exists device_commands (
  id uuid primary key default gen_random_uuid(),
  bridge_id uuid not null references device_bridges(id) on delete cascade,
  device_key text not null,
  action text not null check (action in ('power', 'level')),
  value integer not null,
  status text not null default 'pending' check (status in ('pending', 'sent', 'done', 'failed')),
  error text,
  created_at timestamptz not null default now(),
  done_at timestamptz
);

create unique index if not exists idx_device_bridges_pair on device_bridges(pair_code) where pair_code is not null;
create index if not exists idx_device_bridges_user on device_bridges(user_id);
create index if not exists idx_device_commands_open on device_commands(bridge_id, status, created_at);

alter table device_bridges enable row level security;
alter table device_state enable row level security;
alter table device_readings enable row level security;
alter table device_commands enable row level security;

revoke all on device_bridges, device_state, device_readings, device_commands from public, anon, authenticated;

-- Bridge (Pi) meldet sich an und bekommt einen Kopplungscode.
create or replace function public.bridge_register(p_token text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_hash text;
  v_id uuid;
  v_user uuid;
  v_exists boolean;
  v_code text;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  v_hash := encode(sha256(convert_to(p_token, 'UTF8')), 'hex');

  -- Aufräumen: nie gekoppelte Bridges, die sich 24 h nicht gemeldet haben
  delete from public.device_bridges
   where user_id is null and coalesce(last_seen, created_at) < now() - interval '24 hours';

  select b.id, b.user_id into v_id, v_user from public.device_bridges b where b.token_hash = v_hash;
  v_exists := found;
  if v_exists and v_user is not null then
    return jsonb_build_object('claimed', true);
  end if;

  -- 8 Zeichen ohne verwechselbare (0/O, 1/I), 40 Bit Zufall
  select string_agg(substr('ABCDEFGHJKLMNPQRSTUVWXYZ23456789', (get_byte(s.b, i.n) & 31) + 1, 1), '')
    into v_code
    from (select uuid_send(gen_random_uuid()) as b) s, generate_series(8, 15) as i(n);

  if v_exists then
    update public.device_bridges
       set pair_code = v_code, pair_expires = now() + interval '15 minutes', last_seen = now()
     where id = v_id;
  else
    if (select count(*) from public.device_bridges where user_id is null) >= 200 then
      raise exception 'too many unclaimed bridges';
    end if;
    insert into public.device_bridges (token_hash, pair_code, pair_expires, last_seen)
    values (v_hash, v_code, now() + interval '15 minutes', now());
  end if;

  return jsonb_build_object('claimed', false, 'pair_code', v_code, 'expires_s', 900);
end;
$$;

-- Nutzer bindet eine Bridge per Kopplungscode an sein Konto.
create or replace function public.bridge_claim(p_pair_code text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_code text;
  v_id uuid;
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  v_code := upper(regexp_replace(coalesce(p_pair_code, ''), '[^A-Za-z0-9]', '', 'g'));
  if length(v_code) <> 8 then
    raise exception 'invalid code';
  end if;
  update public.device_bridges
     set user_id = v_uid, pair_code = null, pair_expires = null
   where pair_code = v_code and user_id is null and pair_expires > now()
  returning id into v_id;
  if v_id is null then
    raise exception 'invalid code';
  end if;
  return v_id;
end;
$$;

-- Bridge liefert Status/Messwerte/Quittungen und holt offene Befehle ab.
-- Befehle verfallen nach DB-Uhr (der Pi hat keine Echtzeituhr): nie verspätet schalten.
create or replace function public.bridge_sync(
  p_token text,
  p_states jsonb default '[]',
  p_readings jsonb default '[]',
  p_acks jsonb default '[]',
  p_info jsonb default '{}'
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_b public.device_bridges;
  v_paused boolean;
  v_cmds jsonb := '[]'::jsonb;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  select * into v_b from public.device_bridges b
   where b.token_hash = encode(sha256(convert_to(p_token, 'UTF8')), 'hex');
  if not found then
    raise exception 'unknown bridge';
  end if;

  update public.device_bridges
     set last_seen = now(),
         info = case when jsonb_typeof(p_info) = 'object' then p_info else info end
   where id = v_b.id;

  if v_b.user_id is null then
    return jsonb_build_object('claimed', false, 'now', extract(epoch from now()));
  end if;

  if jsonb_typeof(p_states) = 'array' then
    insert into public.device_state (bridge_id, device_key, kind, name, state, updated_at)
    select v_b.id, q.device_key, q.kind, q.name, q.state, now()
      from (
        select distinct on (s.device_key)
               s.device_key, s.kind, coalesce(s.name, '') as name, coalesce(s.state, '{}'::jsonb) as state
          from jsonb_to_recordset(p_states) as s(device_key text, kind text, name text, state jsonb)
         where s.device_key is not null and length(s.device_key) between 1 and 64
           and s.kind in ('lamp', 'fan')
         order by s.device_key
         limit 8
      ) q
    on conflict (bridge_id, device_key) do update
       set kind = excluded.kind, name = excluded.name, state = excluded.state, updated_at = now();
  end if;

  if jsonb_typeof(p_readings) = 'array' then
    insert into public.device_readings (bridge_id, t, temp_c, rh, fan_pct, fan_rpm, lamp_pct, lamp_on)
    select v_b.id, q.t, q.temp_c, q.rh, q.fan_pct, q.fan_rpm, q.lamp_pct, q.lamp_on
      from (
        select distinct on (r.t) r.t, r.temp_c, r.rh, r.fan_pct, r.fan_rpm, r.lamp_pct, r.lamp_on
          from jsonb_to_recordset(p_readings)
               as r(t timestamptz, temp_c real, rh real, fan_pct smallint, fan_rpm integer, lamp_pct smallint, lamp_on boolean)
         where r.t is not null
           and r.t <= now() + interval '10 minutes'
           and r.t > now() - interval '400 days'
         order by r.t
         limit 300
      ) q
    on conflict (bridge_id, t) do update
       set temp_c = excluded.temp_c, rh = excluded.rh, fan_pct = excluded.fan_pct,
           fan_rpm = excluded.fan_rpm, lamp_pct = excluded.lamp_pct, lamp_on = excluded.lamp_on;
  end if;

  if jsonb_typeof(p_acks) = 'array' then
    update public.device_commands c
       set status = case when a.ok then 'done' else 'failed' end,
           error = case when a.ok then null else left(coalesce(a.error, 'failed'), 200) end,
           done_at = now()
      from jsonb_to_recordset(p_acks) as a(id uuid, ok boolean, error text)
     where c.id = a.id and c.bridge_id = v_b.id and c.status in ('pending', 'sent');
  end if;

  update public.device_commands c
     set status = 'failed', error = 'timeout', done_at = now()
   where c.bridge_id = v_b.id
     and ((c.status = 'pending' and c.created_at < now() - interval '45 seconds')
       or (c.status = 'sent' and c.created_at < now() - interval '120 seconds'));

  v_paused := v_b.pause_until is not null and v_b.pause_until > now();
  if v_paused then
    update public.device_commands c
       set status = 'failed', error = 'paused', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending';
  else
    -- Je Gerät und Aktion zählt nur der neueste offene Befehl.
    update public.device_commands c
       set status = 'failed', error = 'superseded', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending'
       and exists (
         select 1 from public.device_commands n
          where n.bridge_id = c.bridge_id and n.device_key = c.device_key and n.action = c.action
            and n.status = 'pending' and (n.created_at, n.id) > (c.created_at, c.id)
       );
    with picked as (
      update public.device_commands c
         set status = 'sent'
       where c.bridge_id = v_b.id and c.status = 'pending'
      returning c.id, c.device_key, c.action, c.value, c.created_at
    )
    select coalesce(jsonb_agg(jsonb_build_object(
             'id', p.id, 'device_key', p.device_key, 'action', p.action, 'value', p.value
           ) order by p.created_at, p.id), '[]'::jsonb)
      into v_cmds
      from picked p;
  end if;

  return jsonb_build_object(
    'claimed', true,
    'now', extract(epoch from now()),
    'fast', v_b.watch_until is not null and v_b.watch_until > now(),
    'pause_s', case when v_paused then ceil(extract(epoch from (v_b.pause_until - now())))::int else 0 end,
    'commands', v_cmds
  );
end;
$$;

-- App: Status der eigenen Bridge holen und der Bridge signalisieren, dass jemand zuschaut.
create or replace function public.device_poll(p_bridge uuid default null, p_watch boolean default true)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_b public.device_bridges;
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  select * into v_b from public.device_bridges b
   where b.user_id = v_uid and (p_bridge is null or b.id = p_bridge)
   order by b.created_at desc
   limit 1;
  if not found then
    return jsonb_build_object('now', extract(epoch from now()), 'bridge', null);
  end if;
  if p_watch then
    update public.device_bridges set watch_until = now() + interval '20 seconds' where id = v_b.id;
  end if;
  return jsonb_build_object(
    'now', extract(epoch from now()),
    'bridge', jsonb_build_object(
      'id', v_b.id,
      'name', v_b.name,
      'grow_id', v_b.grow_id,
      'last_seen', extract(epoch from v_b.last_seen),
      'pause_until', extract(epoch from v_b.pause_until),
      'info', v_b.info
    ),
    'devices', (
      select coalesce(jsonb_agg(jsonb_build_object(
               'device_key', d.device_key, 'kind', d.kind, 'name', d.name,
               'state', d.state, 'updated_at', extract(epoch from d.updated_at)
             ) order by d.kind desc, d.device_key), '[]'::jsonb)
        from public.device_state d
       where d.bridge_id = v_b.id
    ),
    'commands', (
      select coalesce(jsonb_agg(jsonb_build_object(
               'id', c.id, 'device_key', c.device_key, 'action', c.action,
               'value', c.value, 'status', c.status, 'error', c.error
             ) order by c.created_at), '[]'::jsonb)
        from public.device_commands c
       where c.bridge_id = v_b.id and c.created_at > now() - interval '3 minutes'
    )
  );
end;
$$;

-- App: Befehl einreihen. Nur Aktionen, die die Bridge für das Gerät freigibt (state.caps).
create or replace function public.device_command(p_bridge uuid, p_device_key text, p_action text, p_value integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_kind text;
  v_state jsonb;
  v_value integer;
  v_id uuid;
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  if p_action is null or p_action not in ('power', 'level') or p_value is null then
    raise exception 'invalid command';
  end if;
  select d.kind, d.state into v_kind, v_state
    from public.device_state d
    join public.device_bridges b on b.id = d.bridge_id
   where b.id = p_bridge and b.user_id = v_uid and d.device_key = p_device_key;
  if not found then
    raise exception 'unknown device';
  end if;
  if coalesce(v_state #>> array['caps', p_action], 'false') <> 'true' then
    raise exception 'unsupported';
  end if;
  if (select count(*) from public.device_commands c
       where c.bridge_id = p_bridge and c.created_at > now() - interval '1 minute') >= 30 then
    raise exception 'rate limit';
  end if;

  if p_action = 'power' then
    v_value := case when p_value <> 0 then 1 else 0 end;
  else
    v_value := greatest(case v_kind when 'lamp' then 10 else 25 end, least(100, p_value));
  end if;

  -- Regler wird schnell bewegt: gleichzeitige Aufrufe nacheinander abarbeiten, damit nur der
  -- zuletzt gesetzte Wert offen bleibt. created_at = Zeitpunkt nach der Sperre (nicht Transaktionsbeginn).
  perform pg_advisory_xact_lock(hashtextextended(p_bridge::text || '|' || p_device_key || '|' || p_action, 0));
  update public.device_commands c
     set status = 'failed', error = 'superseded', done_at = now()
   where c.bridge_id = p_bridge and c.device_key = p_device_key
     and c.action = p_action and c.status = 'pending';

  insert into public.device_commands (bridge_id, device_key, action, value, created_at)
  values (p_bridge, p_device_key, p_action, v_value, clock_timestamp())
  returning id into v_id;

  update public.device_bridges
     set watch_until = greatest(coalesce(watch_until, now()), now() + interval '20 seconds')
   where id = p_bridge;
  return v_id;
end;
$$;

-- App: Verlauf, serverseitig auf höchstens 500 Punkte verdichtet (PostgREST kappt sonst bei 1000 Zeilen).
create or replace function public.device_history(p_bridge uuid, p_from timestamptz, p_to timestamptz, p_bucket_s integer default 300)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_bucket integer := greatest(300, coalesce(p_bucket_s, 300));
  v_out jsonb;
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  if not exists (select 1 from public.device_bridges b where b.id = p_bridge and b.user_id = v_uid) then
    raise exception 'unknown bridge';
  end if;
  if p_from is null or p_to is null or p_to <= p_from
     or extract(epoch from (p_to - p_from)) / v_bucket > 500 then
    raise exception 'invalid range';
  end if;
  select coalesce(jsonb_agg(to_jsonb(q) order by q.t), '[]'::jsonb) into v_out
    from (
      select extract(epoch from date_bin(make_interval(secs => v_bucket), r.t, timestamptz '2000-01-01 00:00:00+00'))::bigint as t,
             round(avg(r.temp_c)::numeric, 2) as temp_c,
             round(avg(r.rh)::numeric, 1) as rh,
             round(avg(r.fan_pct))::int as fan_pct,
             round(avg(r.fan_rpm))::int as fan_rpm,
             round(avg(r.lamp_pct))::int as lamp_pct,
             bool_or(r.lamp_on) as lamp_on
        from public.device_readings r
       where r.bridge_id = p_bridge and r.t >= p_from and r.t < p_to
       group by 1
    ) q;
  return v_out;
end;
$$;

-- App: Bluetooth für N Minuten freigeben (0 = fortsetzen).
create or replace function public.device_pause(p_bridge uuid, p_minutes integer)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  update public.device_bridges
     set pause_until = case when coalesce(p_minutes, 0) <= 0 then null
                            else now() + make_interval(mins => least(p_minutes, 60)) end
   where id = p_bridge and user_id = v_uid;
  if not found then
    raise exception 'unknown bridge';
  end if;
end;
$$;

-- App: Grow zuordnen (für phasenabhängige Zielwerte). NULL hebt die Zuordnung auf.
create or replace function public.device_assign_grow(p_bridge uuid, p_grow uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  update public.device_bridges set grow_id = p_grow where id = p_bridge and user_id = v_uid;
  if not found then
    raise exception 'unknown bridge';
  end if;
end;
$$;

-- App: Bridge entkoppeln. Löscht Status, Verlauf und Befehle (Cascade).
create or replace function public.device_unpair(p_bridge uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  delete from public.device_bridges where id = p_bridge and user_id = v_uid;
  if not found then
    raise exception 'unknown bridge';
  end if;
end;
$$;

-- Supabase gibt neuen Funktionen per Default EXECUTE für anon + authenticated → explizit entziehen.
revoke execute on function public.bridge_register(text) from public, anon, authenticated;
revoke execute on function public.bridge_claim(text) from public, anon, authenticated;
revoke execute on function public.bridge_sync(text, jsonb, jsonb, jsonb, jsonb) from public, anon, authenticated;
revoke execute on function public.device_poll(uuid, boolean) from public, anon, authenticated;
revoke execute on function public.device_command(uuid, text, text, integer) from public, anon, authenticated;
revoke execute on function public.device_history(uuid, timestamptz, timestamptz, integer) from public, anon, authenticated;
revoke execute on function public.device_pause(uuid, integer) from public, anon, authenticated;
revoke execute on function public.device_assign_grow(uuid, uuid) from public, anon, authenticated;
revoke execute on function public.device_unpair(uuid) from public, anon, authenticated;

-- Die Bridge nutzt nur den öffentlichen anon key + ihr geheimes Token.
grant execute on function public.bridge_register(text) to anon;
grant execute on function public.bridge_sync(text, jsonb, jsonb, jsonb, jsonb) to anon;
-- Die App braucht ein eingeloggtes Konto.
grant execute on function public.bridge_claim(text) to authenticated;
grant execute on function public.device_poll(uuid, boolean) to authenticated;
grant execute on function public.device_command(uuid, text, text, integer) to authenticated;
grant execute on function public.device_history(uuid, timestamptz, timestamptz, integer) to authenticated;
grant execute on function public.device_pause(uuid, integer) to authenticated;
grant execute on function public.device_assign_grow(uuid, uuid) to authenticated;
grant execute on function public.device_unpair(uuid) to authenticated;

-- ─── GERÄTE-RELAY v1.6.0: Koppeln ohne Konto (Geräte-Token) ─────────────
-- Die App ist lokal-only und hat kein Login mehr. Stattdessen erzeugt jede
-- App-Installation beim Koppeln ein zufälliges Token (bleibt auf dem Gerät,
-- hier liegt nur der SHA-256-Hash). Mehrere Geräte (Handy, Browser) können
-- dieselbe Bridge nutzen: ein gekoppeltes Gerät erzeugt den Code fürs nächste.
-- Setzt den Block GERÄTE-RELAY (v1.4.23) voraus. Idempotent.

create table if not exists device_clients (
  id uuid primary key default gen_random_uuid(),
  bridge_id uuid not null references device_bridges(id) on delete cascade,
  token_hash text not null unique,
  created_at timestamptz not null default now(),
  last_seen timestamptz
);
create index if not exists idx_device_clients_bridge on device_clients(bridge_id);
alter table device_clients enable row level security;
revoke all on device_clients from public, anon, authenticated;

-- Hilfsfunktion: Token → Bridge-ID (nur intern, nicht aufrufbar für Clients)
create or replace function public.device_client_bridge(p_client text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_id uuid;
begin
  if p_client is null or length(p_client) < 32 or length(p_client) > 200 then
    raise exception 'invalid client';
  end if;
  update public.device_clients c
     set last_seen = now()
   where c.token_hash = encode(sha256(convert_to(p_client, 'UTF8')), 'hex')
  returning c.bridge_id into v_id;
  if v_id is null then
    raise exception 'unknown client';
  end if;
  return v_id;
end;
$$;

-- Bridge gilt als gekoppelt, wenn ein Konto (alt) oder mindestens ein Geräte-Token dran hängt.
create or replace function public.bridge_register(p_token text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_hash text;
  v_id uuid;
  v_claimed boolean;
  v_exists boolean;
  v_code text;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  v_hash := encode(sha256(convert_to(p_token, 'UTF8')), 'hex');

  -- Aufräumen: nie gekoppelte Bridges, die sich 24 h nicht gemeldet haben
  delete from public.device_bridges b
   where b.user_id is null
     and not exists (select 1 from public.device_clients c where c.bridge_id = b.id)
     and coalesce(b.last_seen, b.created_at) < now() - interval '24 hours';

  select b.id, (b.user_id is not null or exists (select 1 from public.device_clients c where c.bridge_id = b.id))
    into v_id, v_claimed
    from public.device_bridges b where b.token_hash = v_hash;
  v_exists := found;
  if v_exists and v_claimed then
    return jsonb_build_object('claimed', true);
  end if;

  select string_agg(substr('ABCDEFGHJKLMNPQRSTUVWXYZ23456789', (get_byte(s.b, i.n) & 31) + 1, 1), '')
    into v_code
    from (select uuid_send(gen_random_uuid()) as b) s, generate_series(8, 15) as i(n);

  if v_exists then
    update public.device_bridges
       set pair_code = v_code, pair_expires = now() + interval '15 minutes', last_seen = now()
     where id = v_id;
  else
    if (select count(*) from public.device_bridges where user_id is null) >= 200 then
      raise exception 'too many unclaimed bridges';
    end if;
    insert into public.device_bridges (token_hash, pair_code, pair_expires, last_seen)
    values (v_hash, v_code, now() + interval '15 minutes', now());
  end if;

  return jsonb_build_object('claimed', false, 'pair_code', v_code, 'expires_s', 900);
end;
$$;

-- bridge_sync: wie v1.4.23, nur "gekoppelt" = Konto ODER Geräte-Token.
create or replace function public.bridge_sync(
  p_token text,
  p_states jsonb default '[]',
  p_readings jsonb default '[]',
  p_acks jsonb default '[]',
  p_info jsonb default '{}'
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_b public.device_bridges;
  v_paused boolean;
  v_cmds jsonb := '[]'::jsonb;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  select * into v_b from public.device_bridges b
   where b.token_hash = encode(sha256(convert_to(p_token, 'UTF8')), 'hex');
  if not found then
    raise exception 'unknown bridge';
  end if;

  update public.device_bridges
     set last_seen = now(),
         info = case when jsonb_typeof(p_info) = 'object' then p_info else info end
   where id = v_b.id;

  if v_b.user_id is null and not exists (select 1 from public.device_clients c where c.bridge_id = v_b.id) then
    return jsonb_build_object('claimed', false, 'now', extract(epoch from now()));
  end if;

  if jsonb_typeof(p_states) = 'array' then
    insert into public.device_state (bridge_id, device_key, kind, name, state, updated_at)
    select v_b.id, q.device_key, q.kind, q.name, q.state, now()
      from (
        select distinct on (s.device_key)
               s.device_key, s.kind, coalesce(s.name, '') as name, coalesce(s.state, '{}'::jsonb) as state
          from jsonb_to_recordset(p_states) as s(device_key text, kind text, name text, state jsonb)
         where s.device_key is not null and length(s.device_key) between 1 and 64
           and s.kind in ('lamp', 'fan')
         order by s.device_key
         limit 8
      ) q
    on conflict (bridge_id, device_key) do update
       set kind = excluded.kind, name = excluded.name, state = excluded.state, updated_at = now();
  end if;

  if jsonb_typeof(p_readings) = 'array' then
    insert into public.device_readings (bridge_id, t, temp_c, rh, fan_pct, fan_rpm, lamp_pct, lamp_on)
    select v_b.id, q.t, q.temp_c, q.rh, q.fan_pct, q.fan_rpm, q.lamp_pct, q.lamp_on
      from (
        select distinct on (r.t) r.t, r.temp_c, r.rh, r.fan_pct, r.fan_rpm, r.lamp_pct, r.lamp_on
          from jsonb_to_recordset(p_readings)
               as r(t timestamptz, temp_c real, rh real, fan_pct smallint, fan_rpm integer, lamp_pct smallint, lamp_on boolean)
         where r.t is not null
           and r.t <= now() + interval '10 minutes'
           and r.t > now() - interval '400 days'
         order by r.t
         limit 300
      ) q
    on conflict (bridge_id, t) do update
       set temp_c = excluded.temp_c, rh = excluded.rh, fan_pct = excluded.fan_pct,
           fan_rpm = excluded.fan_rpm, lamp_pct = excluded.lamp_pct, lamp_on = excluded.lamp_on;
  end if;

  if jsonb_typeof(p_acks) = 'array' then
    update public.device_commands c
       set status = case when a.ok then 'done' else 'failed' end,
           error = case when a.ok then null else left(coalesce(a.error, 'failed'), 200) end,
           done_at = now()
      from jsonb_to_recordset(p_acks) as a(id uuid, ok boolean, error text)
     where c.id = a.id and c.bridge_id = v_b.id and c.status in ('pending', 'sent');
  end if;

  update public.device_commands c
     set status = 'failed', error = 'timeout', done_at = now()
   where c.bridge_id = v_b.id
     and ((c.status = 'pending' and c.created_at < now() - interval '45 seconds')
       or (c.status = 'sent' and c.created_at < now() - interval '120 seconds'));

  v_paused := v_b.pause_until is not null and v_b.pause_until > now();
  if v_paused then
    update public.device_commands c
       set status = 'failed', error = 'paused', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending';
  else
    update public.device_commands c
       set status = 'failed', error = 'superseded', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending'
       and exists (
         select 1 from public.device_commands n
          where n.bridge_id = c.bridge_id and n.device_key = c.device_key and n.action = c.action
            and n.status = 'pending' and (n.created_at, n.id) > (c.created_at, c.id)
       );
    with picked as (
      update public.device_commands c
         set status = 'sent'
       where c.bridge_id = v_b.id and c.status = 'pending'
      returning c.id, c.device_key, c.action, c.value, c.created_at
    )
    select coalesce(jsonb_agg(jsonb_build_object(
             'id', p.id, 'device_key', p.device_key, 'action', p.action, 'value', p.value
           ) order by p.created_at, p.id), '[]'::jsonb)
      into v_cmds
      from picked p;
  end if;

  -- Messwerte älter als 400 Tage löschen (Datensparsamkeit)
  delete from public.device_readings r where r.bridge_id = v_b.id and r.t < now() - interval '400 days';

  return jsonb_build_object(
    'claimed', true,
    'now', extract(epoch from now()),
    'fast', v_b.watch_until is not null and v_b.watch_until > now(),
    'pause_s', case when v_paused then ceil(extract(epoch from (v_b.pause_until - now())))::int else 0 end,
    'commands', v_cmds
  );
end;
$$;

-- App: mit Kopplungscode (vom Pi oder von einem schon gekoppelten Gerät) dieses Gerät anmelden.
create or replace function public.client_pair(p_pair_code text, p_client text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_code text;
  v_id uuid;
begin
  if p_client is null or length(p_client) < 32 or length(p_client) > 200 then
    raise exception 'invalid client';
  end if;
  v_code := upper(regexp_replace(coalesce(p_pair_code, ''), '[^A-Za-z0-9]', '', 'g'));
  if length(v_code) <> 8 then
    raise exception 'invalid code';
  end if;
  update public.device_bridges
     set pair_code = null, pair_expires = null
   where pair_code = v_code and pair_expires > now()
  returning id into v_id;
  if v_id is null then
    raise exception 'invalid code';
  end if;
  if (select count(*) from public.device_clients c where c.bridge_id = v_id) >= 10 then
    raise exception 'too many clients';
  end if;
  insert into public.device_clients (bridge_id, token_hash, last_seen)
  values (v_id, encode(sha256(convert_to(p_client, 'UTF8')), 'hex'), now())
  on conflict (token_hash) do update set bridge_id = excluded.bridge_id, last_seen = now();
  return v_id;
end;
$$;

-- App (gekoppelt): Code für ein weiteres Gerät erzeugen, 15 Minuten gültig.
create or replace function public.client_invite(p_client text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_id uuid := public.device_client_bridge(p_client);
  v_code text;
begin
  select string_agg(substr('ABCDEFGHJKLMNPQRSTUVWXYZ23456789', (get_byte(s.b, i.n) & 31) + 1, 1), '')
    into v_code
    from (select uuid_send(gen_random_uuid()) as b) s, generate_series(8, 15) as i(n);
  update public.device_bridges
     set pair_code = v_code, pair_expires = now() + interval '15 minutes'
   where id = v_id;
  return jsonb_build_object('pair_code', v_code, 'expires_s', 900);
end;
$$;

-- App: Status holen und der Bridge signalisieren, dass jemand zuschaut.
create or replace function public.client_poll(p_client text, p_watch boolean default true)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
  v_b public.device_bridges;
begin
  select * into v_b from public.device_bridges b where b.id = v_bridge;
  if p_watch then
    update public.device_bridges set watch_until = now() + interval '20 seconds' where id = v_b.id;
  end if;
  return jsonb_build_object(
    'now', extract(epoch from now()),
    'bridge', jsonb_build_object(
      'id', v_b.id,
      'name', v_b.name,
      'grow_id', v_b.grow_id,
      'last_seen', extract(epoch from v_b.last_seen),
      'pause_until', extract(epoch from v_b.pause_until),
      'info', v_b.info
    ),
    'devices', (
      select coalesce(jsonb_agg(jsonb_build_object(
               'device_key', d.device_key, 'kind', d.kind, 'name', d.name,
               'state', d.state, 'updated_at', extract(epoch from d.updated_at)
             ) order by d.kind desc, d.device_key), '[]'::jsonb)
        from public.device_state d
       where d.bridge_id = v_b.id
    ),
    'commands', (
      select coalesce(jsonb_agg(jsonb_build_object(
               'id', c.id, 'device_key', c.device_key, 'action', c.action,
               'value', c.value, 'status', c.status, 'error', c.error
             ) order by c.created_at), '[]'::jsonb)
        from public.device_commands c
       where c.bridge_id = v_b.id and c.created_at > now() - interval '3 minutes'
    )
  );
end;
$$;

-- App: Befehl einreihen. Nur Aktionen, die die Bridge für das Gerät freigibt (state.caps).
create or replace function public.client_command(p_client text, p_device_key text, p_action text, p_value integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
  v_kind text;
  v_state jsonb;
  v_value integer;
  v_id uuid;
begin
  if p_action is null or p_action not in ('power', 'level') or p_value is null then
    raise exception 'invalid command';
  end if;
  select d.kind, d.state into v_kind, v_state
    from public.device_state d
   where d.bridge_id = v_bridge and d.device_key = p_device_key;
  if not found then
    raise exception 'unknown device';
  end if;
  if coalesce(v_state #>> array['caps', p_action], 'false') <> 'true' then
    raise exception 'unsupported';
  end if;
  if (select count(*) from public.device_commands c
       where c.bridge_id = v_bridge and c.created_at > now() - interval '1 minute') >= 30 then
    raise exception 'rate limit';
  end if;

  if p_action = 'power' then
    v_value := case when p_value <> 0 then 1 else 0 end;
  else
    v_value := greatest(case v_kind when 'lamp' then 10 else 25 end, least(100, p_value));
  end if;

  perform pg_advisory_xact_lock(hashtextextended(v_bridge::text || '|' || p_device_key || '|' || p_action, 0));
  update public.device_commands c
     set status = 'failed', error = 'superseded', done_at = now()
   where c.bridge_id = v_bridge and c.device_key = p_device_key
     and c.action = p_action and c.status = 'pending';

  insert into public.device_commands (bridge_id, device_key, action, value, created_at)
  values (v_bridge, p_device_key, p_action, v_value, clock_timestamp())
  returning id into v_id;

  update public.device_bridges
     set watch_until = greatest(coalesce(watch_until, now()), now() + interval '20 seconds')
   where id = v_bridge;
  return v_id;
end;
$$;

-- App: Verlauf, serverseitig auf höchstens 500 Punkte verdichtet.
create or replace function public.client_history(p_client text, p_from timestamptz, p_to timestamptz, p_bucket_s integer default 300)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
  v_bucket integer := greatest(300, coalesce(p_bucket_s, 300));
  v_out jsonb;
begin
  if p_from is null or p_to is null or p_to <= p_from
     or extract(epoch from (p_to - p_from)) / v_bucket > 500 then
    raise exception 'invalid range';
  end if;
  select coalesce(jsonb_agg(to_jsonb(q) order by q.t), '[]'::jsonb) into v_out
    from (
      select extract(epoch from date_bin(make_interval(secs => v_bucket), r.t, timestamptz '2000-01-01 00:00:00+00'))::bigint as t,
             round(avg(r.temp_c)::numeric, 2) as temp_c,
             round(avg(r.rh)::numeric, 1) as rh,
             round(avg(r.fan_pct))::int as fan_pct,
             round(avg(r.fan_rpm))::int as fan_rpm,
             round(avg(r.lamp_pct))::int as lamp_pct,
             bool_or(r.lamp_on) as lamp_on
        from public.device_readings r
       where r.bridge_id = v_bridge and r.t >= p_from and r.t < p_to
       group by 1
    ) q;
  return v_out;
end;
$$;

-- App: Bluetooth für N Minuten freigeben (0 = fortsetzen).
create or replace function public.client_pause(p_client text, p_minutes integer)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  update public.device_bridges
     set pause_until = case when coalesce(p_minutes, 0) <= 0 then null
                            else now() + make_interval(mins => least(p_minutes, 60)) end
   where id = v_bridge;
end;
$$;

-- App: Grow zuordnen (für phasenabhängige Zielwerte). NULL hebt die Zuordnung auf.
create or replace function public.client_assign_grow(p_client text, p_grow uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  update public.device_bridges set grow_id = p_grow where id = v_bridge;
end;
$$;

-- App: dieses Gerät abmelden. War es das letzte, wird die Bridge samt Status,
-- Verlauf und Befehlen gelöscht (Cascade); der Pi bekommt dann mit --pair einen neuen Code.
create or replace function public.client_unpair(p_client text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  delete from public.device_clients c
   where c.token_hash = encode(sha256(convert_to(p_client, 'UTF8')), 'hex');
  delete from public.device_bridges b
   where b.id = v_bridge and b.user_id is null
     and not exists (select 1 from public.device_clients c where c.bridge_id = b.id);
end;
$$;

revoke execute on function public.device_client_bridge(text) from public, anon, authenticated;
revoke execute on function public.client_pair(text, text) from public, anon, authenticated;
revoke execute on function public.client_invite(text) from public, anon, authenticated;
revoke execute on function public.client_poll(text, boolean) from public, anon, authenticated;
revoke execute on function public.client_command(text, text, text, integer) from public, anon, authenticated;
revoke execute on function public.client_history(text, timestamptz, timestamptz, integer) from public, anon, authenticated;
revoke execute on function public.client_pause(text, integer) from public, anon, authenticated;
revoke execute on function public.client_assign_grow(text, uuid) from public, anon, authenticated;
revoke execute on function public.client_unpair(text) from public, anon, authenticated;

-- Zugriff nur mit geheimem Geräte-Token (anon key + Token, kein Konto nötig).
grant execute on function public.client_pair(text, text) to anon, authenticated;
grant execute on function public.client_invite(text) to anon, authenticated;
grant execute on function public.client_poll(text, boolean) to anon, authenticated;
grant execute on function public.client_command(text, text, text, integer) to anon, authenticated;
grant execute on function public.client_history(text, timestamptz, timestamptz, integer) to anon, authenticated;
grant execute on function public.client_pause(text, integer) to anon, authenticated;
grant execute on function public.client_assign_grow(text, uuid) to anon, authenticated;
grant execute on function public.client_unpair(text) to anon, authenticated;
-- bridge_register / bridge_sync: Rechte aus v1.4.23 bleiben (create or replace behält Grants).

-- ─── GERÄTE-RELAY v1.6.1: Lüfter-Automatik (Grenzen für Temperatur/Feuchte) ──
-- Neue Befehlsart 'auto' mit Parametern (jsonb). Setzt v1.6.0 voraus. Idempotent.

alter table device_commands add column if not exists params jsonb;
alter table device_commands drop constraint if exists device_commands_action_check;
alter table device_commands add constraint device_commands_action_check check (action in ('power', 'level', 'auto'));

-- bridge_sync: wie v1.6.0, Befehle zusätzlich mit 'params'
create or replace function public.bridge_sync(
  p_token text,
  p_states jsonb default '[]',
  p_readings jsonb default '[]',
  p_acks jsonb default '[]',
  p_info jsonb default '{}'
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_b public.device_bridges;
  v_paused boolean;
  v_cmds jsonb := '[]'::jsonb;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  select * into v_b from public.device_bridges b
   where b.token_hash = encode(sha256(convert_to(p_token, 'UTF8')), 'hex');
  if not found then
    raise exception 'unknown bridge';
  end if;

  update public.device_bridges
     set last_seen = now(),
         info = case when jsonb_typeof(p_info) = 'object' then p_info else info end
   where id = v_b.id;

  if v_b.user_id is null and not exists (select 1 from public.device_clients c where c.bridge_id = v_b.id) then
    return jsonb_build_object('claimed', false, 'now', extract(epoch from now()));
  end if;

  if jsonb_typeof(p_states) = 'array' then
    insert into public.device_state (bridge_id, device_key, kind, name, state, updated_at)
    select v_b.id, q.device_key, q.kind, q.name, q.state, now()
      from (
        select distinct on (s.device_key)
               s.device_key, s.kind, coalesce(s.name, '') as name, coalesce(s.state, '{}'::jsonb) as state
          from jsonb_to_recordset(p_states) as s(device_key text, kind text, name text, state jsonb)
         where s.device_key is not null and length(s.device_key) between 1 and 64
           and s.kind in ('lamp', 'fan')
         order by s.device_key
         limit 8
      ) q
    on conflict (bridge_id, device_key) do update
       set kind = excluded.kind, name = excluded.name, state = excluded.state, updated_at = now();
  end if;

  if jsonb_typeof(p_readings) = 'array' then
    insert into public.device_readings (bridge_id, t, temp_c, rh, fan_pct, fan_rpm, lamp_pct, lamp_on)
    select v_b.id, q.t, q.temp_c, q.rh, q.fan_pct, q.fan_rpm, q.lamp_pct, q.lamp_on
      from (
        select distinct on (r.t) r.t, r.temp_c, r.rh, r.fan_pct, r.fan_rpm, r.lamp_pct, r.lamp_on
          from jsonb_to_recordset(p_readings)
               as r(t timestamptz, temp_c real, rh real, fan_pct smallint, fan_rpm integer, lamp_pct smallint, lamp_on boolean)
         where r.t is not null
           and r.t <= now() + interval '10 minutes'
           and r.t > now() - interval '400 days'
         order by r.t
         limit 300
      ) q
    on conflict (bridge_id, t) do update
       set temp_c = excluded.temp_c, rh = excluded.rh, fan_pct = excluded.fan_pct,
           fan_rpm = excluded.fan_rpm, lamp_pct = excluded.lamp_pct, lamp_on = excluded.lamp_on;
  end if;

  if jsonb_typeof(p_acks) = 'array' then
    update public.device_commands c
       set status = case when a.ok then 'done' else 'failed' end,
           error = case when a.ok then null else left(coalesce(a.error, 'failed'), 200) end,
           done_at = now()
      from jsonb_to_recordset(p_acks) as a(id uuid, ok boolean, error text)
     where c.id = a.id and c.bridge_id = v_b.id and c.status in ('pending', 'sent');
  end if;

  update public.device_commands c
     set status = 'failed', error = 'timeout', done_at = now()
   where c.bridge_id = v_b.id
     and ((c.status = 'pending' and c.created_at < now() - interval '45 seconds')
       or (c.status = 'sent' and c.created_at < now() - interval '120 seconds'));

  v_paused := v_b.pause_until is not null and v_b.pause_until > now();
  if v_paused then
    update public.device_commands c
       set status = 'failed', error = 'paused', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending';
  else
    update public.device_commands c
       set status = 'failed', error = 'superseded', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending'
       and exists (
         select 1 from public.device_commands n
          where n.bridge_id = c.bridge_id and n.device_key = c.device_key and n.action = c.action
            and n.status = 'pending' and (n.created_at, n.id) > (c.created_at, c.id)
       );
    with picked as (
      update public.device_commands c
         set status = 'sent'
       where c.bridge_id = v_b.id and c.status = 'pending'
      returning c.id, c.device_key, c.action, c.value, c.params, c.created_at
    )
    select coalesce(jsonb_agg(jsonb_build_object(
             'id', p.id, 'device_key', p.device_key, 'action', p.action, 'value', p.value, 'params', p.params
           ) order by p.created_at, p.id), '[]'::jsonb)
      into v_cmds
      from picked p;
  end if;

  delete from public.device_readings r where r.bridge_id = v_b.id and r.t < now() - interval '400 days';

  return jsonb_build_object(
    'claimed', true,
    'now', extract(epoch from now()),
    'fast', v_b.watch_until is not null and v_b.watch_until > now(),
    'pause_s', case when v_paused then ceil(extract(epoch from (v_b.pause_until - now())))::int else 0 end,
    'commands', v_cmds
  );
end;
$$;

-- App: Automatik-Grenzen des Lüfters setzen. Nur wenn die Bridge 'auto' für das Gerät freigibt.
create or replace function public.client_auto(p_client text, p_device_key text,
                                              p_t_min integer, p_t_max integer, p_rh_min integer, p_rh_max integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
  v_state jsonb;
  v_id uuid;
begin
  if p_t_min is null or p_t_max is null or p_rh_min is null or p_rh_max is null
     or p_t_min < -18 or p_t_max > 38 or p_t_min > p_t_max - 2
     or p_rh_min < 20 or p_rh_max > 95 or p_rh_min > p_rh_max - 2 then
    raise exception 'invalid limits';
  end if;
  select d.state into v_state from public.device_state d
   where d.bridge_id = v_bridge and d.device_key = p_device_key and d.kind = 'fan';
  if not found then
    raise exception 'unknown device';
  end if;
  if coalesce(v_state #>> array['caps', 'auto'], 'false') <> 'true' then
    raise exception 'unsupported';
  end if;
  if (select count(*) from public.device_commands c
       where c.bridge_id = v_bridge and c.created_at > now() - interval '1 minute') >= 30 then
    raise exception 'rate limit';
  end if;

  perform pg_advisory_xact_lock(hashtextextended(v_bridge::text || '|' || p_device_key || '|auto', 0));
  update public.device_commands c
     set status = 'failed', error = 'superseded', done_at = now()
   where c.bridge_id = v_bridge and c.device_key = p_device_key and c.action = 'auto' and c.status = 'pending';

  insert into public.device_commands (bridge_id, device_key, action, value, params, created_at)
  values (v_bridge, p_device_key, 'auto', 0,
          jsonb_build_object('t_min', p_t_min, 't_max', p_t_max, 'rh_min', p_rh_min, 'rh_max', p_rh_max),
          clock_timestamp())
  returning id into v_id;

  update public.device_bridges
     set watch_until = greatest(coalesce(watch_until, now()), now() + interval '20 seconds')
   where id = v_bridge;
  return v_id;
end;
$$;

revoke execute on function public.client_auto(text, text, integer, integer, integer, integer) from public, anon, authenticated;
grant execute on function public.client_auto(text, text, integer, integer, integer, integer) to anon, authenticated;

-- ─── GERÄTE-RELAY v1.6.2: VPD-Steuerung, Lampen-Zeitschaltung, Temperatur-Max bis 45 °C ──
-- Setzt v1.6.1 voraus. Idempotent.

alter table device_commands drop constraint if exists device_commands_action_check;
alter table device_commands add constraint device_commands_action_check
  check (action in ('power', 'level', 'auto', 'vpd', 'timer'));

-- Intern: Befehl mit Parametern einreihen (Freigabe per state.caps, Ratenlimit, ältere gleichartige ablösen)
create or replace function public.device_enqueue(p_bridge uuid, p_device_key text, p_action text, p_params jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_state jsonb;
  v_id uuid;
begin
  select d.state into v_state from public.device_state d
   where d.bridge_id = p_bridge and d.device_key = p_device_key;
  if not found then
    raise exception 'unknown device';
  end if;
  if coalesce(v_state #>> array['caps', p_action], 'false') <> 'true' then
    raise exception 'unsupported';
  end if;
  if (select count(*) from public.device_commands c
       where c.bridge_id = p_bridge and c.created_at > now() - interval '1 minute') >= 30 then
    raise exception 'rate limit';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(p_bridge::text || '|' || p_device_key || '|' || p_action, 0));
  update public.device_commands c
     set status = 'failed', error = 'superseded', done_at = now()
   where c.bridge_id = p_bridge and c.device_key = p_device_key and c.action = p_action and c.status = 'pending';
  insert into public.device_commands (bridge_id, device_key, action, value, params, created_at)
  values (p_bridge, p_device_key, p_action, 0, p_params, clock_timestamp())
  returning id into v_id;
  update public.device_bridges
     set watch_until = greatest(coalesce(watch_until, now()), now() + interval '20 seconds')
   where id = p_bridge;
  return v_id;
end;
$$;
revoke execute on function public.device_enqueue(uuid, text, text, jsonb) from public, anon, authenticated;

-- Lüfter-Grenzen: T-Max jetzt bis 45 °C (vom Gerät angenommen)
create or replace function public.client_auto(p_client text, p_device_key text,
                                              p_t_min integer, p_t_max integer, p_rh_min integer, p_rh_max integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  if p_t_min is null or p_t_max is null or p_rh_min is null or p_rh_max is null
     or p_t_min < -18 or p_t_max > 45 or p_t_min > p_t_max - 2
     or p_rh_min < 20 or p_rh_max > 95 or p_rh_min > p_rh_max - 2 then
    raise exception 'invalid limits';
  end if;
  return public.device_enqueue(v_bridge, p_device_key, 'auto',
    jsonb_build_object('t_min', p_t_min, 't_max', p_t_max, 'rh_min', p_rh_min, 'rh_max', p_rh_max));
end;
$$;

-- VPD-Steuerung: Ziel-VPD-Minimum (kPa) oder NULL = aus. Die Bridge führt rF-Max nach.
create or replace function public.client_vpd(p_client text, p_device_key text, p_vpd_min numeric)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  if p_vpd_min is not null and (p_vpd_min < 0.4 or p_vpd_min > 1.6) then
    raise exception 'invalid limits';
  end if;
  return public.device_enqueue(v_bridge, p_device_key, 'vpd',
    jsonb_build_object('vpd_min', round(p_vpd_min, 2)));
end;
$$;

-- Lampen-Zeitschaltung: Start in Ortszeit "HH:MM", Lichtdauer in Minuten (60–1440, 15er-Schritte)
create or replace function public.client_timer(p_client text, p_device_key text, p_start text, p_minutes integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  if p_start is null or p_start !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
     or p_minutes is null or p_minutes < 60 or p_minutes > 1440 or p_minutes % 15 <> 0 then
    raise exception 'invalid limits';
  end if;
  return public.device_enqueue(v_bridge, p_device_key, 'timer',
    jsonb_build_object('start', p_start, 'minutes', p_minutes));
end;
$$;

revoke execute on function public.client_vpd(text, text, numeric) from public, anon, authenticated;
revoke execute on function public.client_timer(text, text, text, integer) from public, anon, authenticated;
grant execute on function public.client_vpd(text, text, numeric) to anon, authenticated;
grant execute on function public.client_timer(text, text, text, integer) to anon, authenticated;

-- ─── GERÄTE-RELAY v1.6.3: Sonnenauf-/-untergang + Ziel-Helligkeit der Lampe ──
-- Setzt v1.6.2 voraus. Idempotent.

alter table device_commands drop constraint if exists device_commands_action_check;
alter table device_commands add constraint device_commands_action_check
  check (action in ('power', 'level', 'auto', 'vpd', 'timer', 'ramp'));

-- Rampen: Dauer je 0–120 min (0 = aus), Ziel-Helligkeit 10–100 %. Die Bridge fährt die Rampen.
create or replace function public.client_ramp(p_client text, p_device_key text, p_rise integer, p_set integer, p_level integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  if p_rise is null or p_set is null or p_level is null
     or p_rise < 0 or p_rise > 120 or p_set < 0 or p_set > 120 or p_level < 10 or p_level > 100 then
    raise exception 'invalid limits';
  end if;
  return public.device_enqueue(v_bridge, p_device_key, 'ramp',
    jsonb_build_object('rise', p_rise, 'set', p_set, 'level', p_level));
end;
$$;

revoke execute on function public.client_ramp(text, text, integer, integer, integer) from public, anon, authenticated;
grant execute on function public.client_ramp(text, text, integer, integer, integer) to anon, authenticated;

-- ═══ v1.7.3: Grow-Kurzinfo fürs Pi-Display ══════════════════════════════
-- Die App schickt für den Grow, der im Zelt steht, eine kleine Zusammenfassung: letztes Gießen
-- (Zeit, Menge, gedüngt, EC/pH) und die gemessenen EC-Werte der Check-ins. Keine Fotos, keine Notizen.
-- Wird überschrieben (nur der letzte Stand) und mit der Bridge gelöscht.
alter table device_bridges add column if not exists grow_card jsonb;

create or replace function public.client_grow_card(p_client text, p_card jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  if p_card is not null and (jsonb_typeof(p_card) <> 'object' or length(p_card::text) > 16000) then
    raise exception 'invalid card';
  end if;
  update public.device_bridges set grow_card = p_card where id = v_bridge;
end;
$$;

revoke execute on function public.client_grow_card(text, jsonb) from public, anon, authenticated;
grant execute on function public.client_grow_card(text, jsonb) to anon, authenticated;

create or replace function public.bridge_grow_card(p_token text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_card jsonb;
  v_found boolean;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  select b.grow_card, true into v_card, v_found from public.device_bridges b
   where b.token_hash = encode(sha256(convert_to(p_token, 'UTF8')), 'hex');
  if v_found is null then
    raise exception 'unknown bridge';
  end if;
  return v_card;
end;
$$;

revoke execute on function public.bridge_grow_card(text) from public, anon, authenticated;
grant execute on function public.bridge_grow_card(text) to anon, authenticated;


-- ═══ v1.7.8: VPD-Ziel im Verlauf ════════════════════════════════════════
-- Die Bridge schickt mit jedem 5-min-Wert das gerade gültige VPD-Ziel (null = VPD-Steuerung aus).
-- So zeigen die Graphen, welches Ziel wann galt (statt das heutige über den ganzen Zeitraum).
alter table device_readings add column if not exists vpd_target real;

create or replace function public.bridge_sync(
  p_token text,
  p_states jsonb default '[]',
  p_readings jsonb default '[]',
  p_acks jsonb default '[]',
  p_info jsonb default '{}'
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_b public.device_bridges;
  v_paused boolean;
  v_cmds jsonb := '[]'::jsonb;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  select * into v_b from public.device_bridges b
   where b.token_hash = encode(sha256(convert_to(p_token, 'UTF8')), 'hex');
  if not found then
    raise exception 'unknown bridge';
  end if;

  update public.device_bridges
     set last_seen = now(),
         info = case when jsonb_typeof(p_info) = 'object' then p_info else info end
   where id = v_b.id;

  if v_b.user_id is null and not exists (select 1 from public.device_clients c where c.bridge_id = v_b.id) then
    return jsonb_build_object('claimed', false, 'now', extract(epoch from now()));
  end if;

  if jsonb_typeof(p_states) = 'array' then
    insert into public.device_state (bridge_id, device_key, kind, name, state, updated_at)
    select v_b.id, q.device_key, q.kind, q.name, q.state, now()
      from (
        select distinct on (s.device_key)
               s.device_key, s.kind, coalesce(s.name, '') as name, coalesce(s.state, '{}'::jsonb) as state
          from jsonb_to_recordset(p_states) as s(device_key text, kind text, name text, state jsonb)
         where s.device_key is not null and length(s.device_key) between 1 and 64
           and s.kind in ('lamp', 'fan')
         order by s.device_key
         limit 8
      ) q
    on conflict (bridge_id, device_key) do update
       set kind = excluded.kind, name = excluded.name, state = excluded.state, updated_at = now();
  end if;

  if jsonb_typeof(p_readings) = 'array' then
    insert into public.device_readings (bridge_id, t, temp_c, rh, fan_pct, fan_rpm, lamp_pct, lamp_on, vpd_target)
    select v_b.id, q.t, q.temp_c, q.rh, q.fan_pct, q.fan_rpm, q.lamp_pct, q.lamp_on, q.vpd_target
      from (
        select distinct on (r.t) r.t, r.temp_c, r.rh, r.fan_pct, r.fan_rpm, r.lamp_pct, r.lamp_on, r.vpd_target
          from jsonb_to_recordset(p_readings)
               as r(t timestamptz, temp_c real, rh real, fan_pct smallint, fan_rpm integer, lamp_pct smallint, lamp_on boolean, vpd_target real)
         where r.t is not null
           and r.t <= now() + interval '10 minutes'
           and r.t > now() - interval '400 days'
         order by r.t
         limit 300
      ) q
    on conflict (bridge_id, t) do update
       set temp_c = excluded.temp_c, rh = excluded.rh, fan_pct = excluded.fan_pct,
           fan_rpm = excluded.fan_rpm, lamp_pct = excluded.lamp_pct, lamp_on = excluded.lamp_on,
           vpd_target = excluded.vpd_target;
  end if;

  if jsonb_typeof(p_acks) = 'array' then
    update public.device_commands c
       set status = case when a.ok then 'done' else 'failed' end,
           error = case when a.ok then null else left(coalesce(a.error, 'failed'), 200) end,
           done_at = now()
      from jsonb_to_recordset(p_acks) as a(id uuid, ok boolean, error text)
     where c.id = a.id and c.bridge_id = v_b.id and c.status in ('pending', 'sent');
  end if;

  update public.device_commands c
     set status = 'failed', error = 'timeout', done_at = now()
   where c.bridge_id = v_b.id
     and ((c.status = 'pending' and c.created_at < now() - interval '45 seconds')
       or (c.status = 'sent' and c.created_at < now() - interval '120 seconds'));

  v_paused := v_b.pause_until is not null and v_b.pause_until > now();
  if v_paused then
    update public.device_commands c
       set status = 'failed', error = 'paused', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending';
  else
    update public.device_commands c
       set status = 'failed', error = 'superseded', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending'
       and exists (
         select 1 from public.device_commands n
          where n.bridge_id = c.bridge_id and n.device_key = c.device_key and n.action = c.action
            and n.status = 'pending' and (n.created_at, n.id) > (c.created_at, c.id)
       );
    with picked as (
      update public.device_commands c
         set status = 'sent'
       where c.bridge_id = v_b.id and c.status = 'pending'
      returning c.id, c.device_key, c.action, c.value, c.params, c.created_at
    )
    select coalesce(jsonb_agg(jsonb_build_object(
             'id', p.id, 'device_key', p.device_key, 'action', p.action, 'value', p.value, 'params', p.params
           ) order by p.created_at, p.id), '[]'::jsonb)
      into v_cmds
      from picked p;
  end if;

  delete from public.device_readings r where r.bridge_id = v_b.id and r.t < now() - interval '400 days';

  return jsonb_build_object(
    'claimed', true,
    'now', extract(epoch from now()),
    'fast', v_b.watch_until is not null and v_b.watch_until > now(),
    'pause_s', case when v_paused then ceil(extract(epoch from (v_b.pause_until - now())))::int else 0 end,
    'commands', v_cmds
  );
end;
$$;

create or replace function public.client_history(p_client text, p_from timestamptz, p_to timestamptz, p_bucket_s integer default 300)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
  v_bucket integer := greatest(300, coalesce(p_bucket_s, 300));
  v_out jsonb;
begin
  if p_from is null or p_to is null or p_to <= p_from
     or extract(epoch from (p_to - p_from)) / v_bucket > 500 then
    raise exception 'invalid range';
  end if;
  select coalesce(jsonb_agg(to_jsonb(q) order by q.t), '[]'::jsonb) into v_out
    from (
      select extract(epoch from date_bin(make_interval(secs => v_bucket), r.t, timestamptz '2000-01-01 00:00:00+00'))::bigint as t,
             round(avg(r.temp_c)::numeric, 2) as temp_c,
             round(avg(r.rh)::numeric, 1) as rh,
             round(avg(r.fan_pct))::int as fan_pct,
             round(avg(r.fan_rpm))::int as fan_rpm,
             round(avg(r.lamp_pct))::int as lamp_pct,
             bool_or(r.lamp_on) as lamp_on,
             round(avg(r.vpd_target)::numeric, 2) as vpd_target
        from public.device_readings r
       where r.bridge_id = v_bridge and r.t >= p_from and r.t < p_to
       group by 1
    ) q;
  return v_out;
end;
$$;


-- ═══ v1.7.9: Alte Cloud-Daten (Sync/Community aus v1.4) für Fremde sperren ═══════════════════
-- Seit der Umstellung auf lokal-only nutzt die App grows/checkins/profiles/Likes/Follows nicht mehr.
-- Die alten "öffentlich lesbar"-Regeln (Community-Feed) erlauben aber noch jedem mit dem App-Schlüssel,
-- alle als öffentlich markierten Grows/Check-ins samt (signierter) Foto-Links zu lesen.
-- Dieser Block LÖSCHT NICHTS – er nimmt nur die öffentlichen Leserechte weg.
-- Eingeloggte Nutzer sähen weiter nur ihre eigenen Daten (alte Regeln „own“ bleiben).

drop policy if exists "Public grows readable" on grows;
drop policy if exists "Public checkins readable" on checkins;
drop policy if exists "Profiles public read" on profiles;
create policy "Profiles read own" on profiles for select to authenticated using (auth.uid() = id);
drop policy if exists "Likes public read" on checkin_likes;
drop policy if exists "Follows public read" on follows;

-- Ohne Login (anon) gar kein Zugriff mehr auf die Alt-Tabellen
revoke all on table grows, checkins, profiles, checkin_likes, follows, reports from anon;

-- Prüfen (sollte jeweils 0 Zeilen für anon liefern bzw. "permission denied"):
--   select count(*) from grows; select count(*) from checkins;  (im SQL Editor als postgres sichtbar = Datenbestand)


-- ═══ v1.7.10: Alte Cloud-Daten (Sync/Community aus v1.4) ENDGÜLTIG löschen ═══════════════════
-- Auf Wunsch des Nutzers (2026-11-28): alle Grows, Check-ins, Profile, Likes, Follows, Meldungen
-- von beiden Nutzern. Die Geräte-Funktion (device_*) bleibt unberührt.
-- NICHT umkehrbar.

begin;

-- 1. Bridge vom alten Konto lösen: device_bridges.user_id hängt per "on delete cascade" am Konto.
--    Ohne diesen Schritt würde das spätere Löschen der Konten die Bridge samt Verlauf mitlöschen!
--    Die Kopplung läuft heute über Geräte-Tokens (device_clients) und bleibt bestehen.
update public.device_bridges set user_id = null where user_id is not null;

-- 2. Alt-Daten löschen
delete from public.checkin_likes;
delete from public.follows;
delete from public.reports;
delete from public.checkins;
delete from public.grows;
delete from public.profiles;

commit;

-- Kontrolle (alles 0, Bridge noch da):
select (select count(*) from public.grows) as grows,
       (select count(*) from public.checkins) as checkins,
       (select count(*) from public.profiles) as profiles,
       (select count(*) from public.device_bridges) as bridges,
       (select count(*) from public.device_clients) as geraete_tokens;


-- ═══ v1.7.11: Außensensor im Verlauf ════════════════════════════════════
-- Die Bridge schickt mit jedem 5-min-Wert auch Außentemperatur/-feuchte (null = kein Außensensor).
-- Damit zeigt der Klima-Graph Zelt und Außen übereinander. Löscht nichts.
alter table device_readings add column if not exists out_temp_c real;
alter table device_readings add column if not exists out_rh real;

create or replace function public.bridge_sync(
  p_token text,
  p_states jsonb default '[]',
  p_readings jsonb default '[]',
  p_acks jsonb default '[]',
  p_info jsonb default '{}'
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_b public.device_bridges;
  v_paused boolean;
  v_cmds jsonb := '[]'::jsonb;
begin
  if p_token is null or length(p_token) < 32 or length(p_token) > 200 then
    raise exception 'invalid token';
  end if;
  select * into v_b from public.device_bridges b
   where b.token_hash = encode(sha256(convert_to(p_token, 'UTF8')), 'hex');
  if not found then
    raise exception 'unknown bridge';
  end if;

  update public.device_bridges
     set last_seen = now(),
         info = case when jsonb_typeof(p_info) = 'object' then p_info else info end
   where id = v_b.id;

  if v_b.user_id is null and not exists (select 1 from public.device_clients c where c.bridge_id = v_b.id) then
    return jsonb_build_object('claimed', false, 'now', extract(epoch from now()));
  end if;

  if jsonb_typeof(p_states) = 'array' then
    insert into public.device_state (bridge_id, device_key, kind, name, state, updated_at)
    select v_b.id, q.device_key, q.kind, q.name, q.state, now()
      from (
        select distinct on (s.device_key)
               s.device_key, s.kind, coalesce(s.name, '') as name, coalesce(s.state, '{}'::jsonb) as state
          from jsonb_to_recordset(p_states) as s(device_key text, kind text, name text, state jsonb)
         where s.device_key is not null and length(s.device_key) between 1 and 64
           and s.kind in ('lamp', 'fan')
         order by s.device_key
         limit 8
      ) q
    on conflict (bridge_id, device_key) do update
       set kind = excluded.kind, name = excluded.name, state = excluded.state, updated_at = now();
  end if;

  if jsonb_typeof(p_readings) = 'array' then
    insert into public.device_readings (bridge_id, t, temp_c, rh, fan_pct, fan_rpm, lamp_pct, lamp_on, vpd_target, out_temp_c, out_rh)
    select v_b.id, q.t, q.temp_c, q.rh, q.fan_pct, q.fan_rpm, q.lamp_pct, q.lamp_on, q.vpd_target, q.out_temp_c, q.out_rh
      from (
        select distinct on (r.t) r.t, r.temp_c, r.rh, r.fan_pct, r.fan_rpm, r.lamp_pct, r.lamp_on, r.vpd_target, r.out_temp_c, r.out_rh
          from jsonb_to_recordset(p_readings)
               as r(t timestamptz, temp_c real, rh real, fan_pct smallint, fan_rpm integer, lamp_pct smallint, lamp_on boolean, vpd_target real, out_temp_c real, out_rh real)
         where r.t is not null
           and r.t <= now() + interval '10 minutes'
           and r.t > now() - interval '400 days'
         order by r.t
         limit 300
      ) q
    on conflict (bridge_id, t) do update
       set temp_c = excluded.temp_c, rh = excluded.rh, fan_pct = excluded.fan_pct,
           fan_rpm = excluded.fan_rpm, lamp_pct = excluded.lamp_pct, lamp_on = excluded.lamp_on,
           vpd_target = excluded.vpd_target, out_temp_c = excluded.out_temp_c, out_rh = excluded.out_rh;
  end if;

  if jsonb_typeof(p_acks) = 'array' then
    update public.device_commands c
       set status = case when a.ok then 'done' else 'failed' end,
           error = case when a.ok then null else left(coalesce(a.error, 'failed'), 200) end,
           done_at = now()
      from jsonb_to_recordset(p_acks) as a(id uuid, ok boolean, error text)
     where c.id = a.id and c.bridge_id = v_b.id and c.status in ('pending', 'sent');
  end if;

  update public.device_commands c
     set status = 'failed', error = 'timeout', done_at = now()
   where c.bridge_id = v_b.id
     and ((c.status = 'pending' and c.created_at < now() - interval '45 seconds')
       or (c.status = 'sent' and c.created_at < now() - interval '120 seconds'));

  v_paused := v_b.pause_until is not null and v_b.pause_until > now();
  if v_paused then
    update public.device_commands c
       set status = 'failed', error = 'paused', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending';
  else
    update public.device_commands c
       set status = 'failed', error = 'superseded', done_at = now()
     where c.bridge_id = v_b.id and c.status = 'pending'
       and exists (
         select 1 from public.device_commands n
          where n.bridge_id = c.bridge_id and n.device_key = c.device_key and n.action = c.action
            and n.status = 'pending' and (n.created_at, n.id) > (c.created_at, c.id)
       );
    with picked as (
      update public.device_commands c
         set status = 'sent'
       where c.bridge_id = v_b.id and c.status = 'pending'
      returning c.id, c.device_key, c.action, c.value, c.params, c.created_at
    )
    select coalesce(jsonb_agg(jsonb_build_object(
             'id', p.id, 'device_key', p.device_key, 'action', p.action, 'value', p.value, 'params', p.params
           ) order by p.created_at, p.id), '[]'::jsonb)
      into v_cmds
      from picked p;
  end if;

  delete from public.device_readings r where r.bridge_id = v_b.id and r.t < now() - interval '400 days';

  return jsonb_build_object(
    'claimed', true,
    'now', extract(epoch from now()),
    'fast', v_b.watch_until is not null and v_b.watch_until > now(),
    'pause_s', case when v_paused then ceil(extract(epoch from (v_b.pause_until - now())))::int else 0 end,
    'commands', v_cmds
  );
end;
$$;

create or replace function public.client_history(p_client text, p_from timestamptz, p_to timestamptz, p_bucket_s integer default 300)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
  v_bucket integer := greatest(300, coalesce(p_bucket_s, 300));
  v_out jsonb;
begin
  if p_from is null or p_to is null or p_to <= p_from
     or extract(epoch from (p_to - p_from)) / v_bucket > 500 then
    raise exception 'invalid range';
  end if;
  select coalesce(jsonb_agg(to_jsonb(q) order by q.t), '[]'::jsonb) into v_out
    from (
      select extract(epoch from date_bin(make_interval(secs => v_bucket), r.t, timestamptz '2000-01-01 00:00:00+00'))::bigint as t,
             round(avg(r.temp_c)::numeric, 2) as temp_c,
             round(avg(r.rh)::numeric, 1) as rh,
             round(avg(r.fan_pct))::int as fan_pct,
             round(avg(r.fan_rpm))::int as fan_rpm,
             round(avg(r.lamp_pct))::int as lamp_pct,
             bool_or(r.lamp_on) as lamp_on,
             round(avg(r.vpd_target)::numeric, 2) as vpd_target,
             round(avg(r.out_temp_c)::numeric, 2) as out_temp_c,
             round(avg(r.out_rh)::numeric, 1) as out_rh
        from public.device_readings r
       where r.bridge_id = v_bridge and r.t >= p_from and r.t < p_to
       group by 1
    ) q;
  return v_out;
end;
$$;


-- ═══ v1.7.12: Lüfterregelung aus der App schalten ═══════════════════════
-- Neue Befehlsart 'fanreg' {on, min, max}; die Bridge führt sie aus (Sweet-Spot-Suche zwischen min und max).
-- Löscht nichts.
alter table device_commands drop constraint if exists device_commands_action_check;
alter table device_commands add constraint device_commands_action_check
  check (action in ('power', 'level', 'auto', 'vpd', 'timer', 'ramp', 'fanreg'));

create or replace function public.client_fanreg(p_client text, p_device_key text, p_on boolean, p_min integer, p_max integer)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_bridge uuid := public.device_client_bridge(p_client);
begin
  if p_on is null or p_min is null or p_max is null or p_min < 25 or p_max > 100 or p_min > p_max - 5 then
    raise exception 'invalid limits';
  end if;
  return public.device_enqueue(v_bridge, p_device_key, 'fanreg',
    jsonb_build_object('on', p_on, 'min', p_min, 'max', p_max));
end;
$$;

revoke execute on function public.client_fanreg(text, text, boolean, integer, integer) from public, anon, authenticated;
grant execute on function public.client_fanreg(text, text, boolean, integer, integer) to anon, authenticated;
