-- ============================================================================
-- Nagar Ninjas — Supabase PostgreSQL Schema, RBAC & Row Level Security (RLS)
-- ============================================================================
-- Run this SQL in your Supabase Project → SQL Editor before enabling the app.
-- Authentication is managed exclusively by Supabase Auth (auth.users).
-- ============================================================================

-- 1. User Profiles (application-specific public/private data, NO passwords)
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  full_name text not null check (char_length(full_name) >= 2),
  username text not null unique check (char_length(trim(username)) between 1 and 50),
  avatar_url text not null default '',
  bio text not null default '',
  location text not null default '',
  privacy_prefs jsonb not null default '{"public_profile": true, "show_location": true, "allow_messages": true}'::jsonb,
  notification_prefs jsonb not null default '{"likes": true, "comments": true, "status_updates": true, "messages": true, "announcements": true}'::jsonb,
  terms_accepted_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 2. Separate RBAC Roles Table (prevents users from escalating their own role)
do $$ begin
  create type public.app_role as enum ('citizen', 'moderator', 'government_authority', 'super_admin');
exception
  when duplicate_object then null;
end $$;

create table if not exists public.user_roles (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  role public.app_role not null default 'citizen',
  assigned_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (user_id, role)
);

-- Security-definer role check helper for RLS policies
create or replace function public.has_role(_user_id uuid, _role public.app_role)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.user_roles
    where user_id = _user_id and role = _role
  );
$$;

create or replace function public.is_staff(_user_id uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.user_roles
    where user_id = _user_id
      and role in ('moderator', 'government_authority', 'super_admin')
  );
$$;

-- 3. Automatic profile + default 'citizen' role creation trigger on signup
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  raw_username text;
  clean_name text;
begin
  raw_username := lower(coalesce(
    nullif(trim(new.raw_user_meta_data ->> 'username'), ''),
    'citizen_' || substr(replace(new.id::text, '-', ''), 1, 10)
  ));
  clean_name := coalesce(
    nullif(trim(new.raw_user_meta_data ->> 'full_name'), ''),
    'Citizen'
  );

  insert into public.profiles (id, full_name, username, location, terms_accepted_at)
  values (
    new.id,
    clean_name,
    raw_username,
    coalesce(trim(new.raw_user_meta_data ->> 'location'), ''),
    now()
  )
  on conflict (id) do nothing;

  insert into public.user_roles (user_id, role)
  values (new.id, 'citizen')
  on conflict (user_id, role) do nothing;

  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- 4. Core Application Tables
create table if not exists public.reports (
  id bigint generated always as identity primary key,
  complaint_code text not null unique,
  user_id uuid not null references auth.users(id) on delete cascade,
  title text not null,
  description text not null,
  category text not null check (category in ('Roads', 'Water', 'Electricity', 'Drainage', 'Sanitation', 'Public Infrastructure', 'Other')),
  image_paths jsonb not null default '[]'::jsonb,
  video_path text not null default '',
  location text not null,
  exact_address text not null default '',
  latitude double precision,
  longitude double precision,
  is_anonymous boolean not null default false,
  is_hidden boolean not null default false,
  ai_priority_score numeric(5,2) not null default 0,
  ai_priority_band text not null default 'Low' check (ai_priority_band in ('Critical', 'High', 'Medium', 'Low')),
  ai_override_band text check (ai_override_band in ('Critical', 'High', 'Medium', 'Low')),
  ai_override_reason text not null default '',
  status text not null default 'Pending' check (status in ('Pending', 'Under Review', 'Assigned', 'Work in Progress', 'Resolved', 'Rejected')),
  assigned_department text not null default '',
  resolution_info text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.comments (
  id bigint generated always as identity primary key,
  report_id bigint not null references public.reports(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  comment_text text not null check (char_length(comment_text) between 1 and 500),
  created_at timestamptz not null default now()
);

create table if not exists public.messages (
  id bigint generated always as identity primary key,
  sender_id uuid not null references auth.users(id) on delete cascade,
  receiver_id uuid not null references auth.users(id) on delete cascade,
  message text not null check (char_length(message) between 1 and 1000),
  is_read boolean not null default false,
  created_at timestamptz not null default now()
);

create table if not exists public.notifications (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  actor_id uuid references auth.users(id) on delete set null,
  report_id bigint references public.reports(id) on delete cascade,
  notification_text text not null,
  notification_type text not null,
  is_read boolean not null default false,
  created_at timestamptz not null default now()
);

create table if not exists public.audit_logs (
  id bigint generated always as identity primary key,
  actor_id uuid references auth.users(id) on delete set null,
  action text not null,
  target_type text not null,
  target_id text not null default '',
  details text not null default '',
  created_at timestamptz not null default now()
);

create table if not exists public.likes (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  report_id bigint not null references public.reports(id) on delete cascade,
  created_at timestamptz not null default now(),
  unique (user_id, report_id)
);

create table if not exists public.saved_reports (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  report_id bigint not null references public.reports(id) on delete cascade,
  created_at timestamptz not null default now(),
  unique (user_id, report_id)
);

create table if not exists public.follows (
  id bigint generated always as identity primary key,
  follower_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  following_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  unique (follower_id, following_id),
  check (follower_id <> following_id)
);

create table if not exists public.complaint_history (
  id bigint generated always as identity primary key,
  report_id bigint not null references public.reports(id) on delete cascade,
  previous_status text,
  new_status text not null,
  updated_by_id uuid references auth.users(id) on delete set null,
  updated_by_name text not null,
  department text not null default '',
  remarks text not null,
  created_at timestamptz not null default now()
);

create table if not exists public.representatives (
  id bigint generated always as identity primary key,
  name text not null,
  role text not null,
  department text not null,
  location text not null,
  ward text not null,
  contact_email text not null,
  office_hours text not null,
  is_demo boolean not null default false
);

-- 5. Enable Row Level Security (RLS) on ALL tables
alter table public.profiles enable row level security;
alter table public.user_roles enable row level security;
alter table public.reports enable row level security;
alter table public.comments enable row level security;
alter table public.likes enable row level security;
alter table public.saved_reports enable row level security;
alter table public.follows enable row level security;
alter table public.messages enable row level security;
alter table public.notifications enable row level security;
alter table public.complaint_history enable row level security;
alter table public.audit_logs enable row level security;
alter table public.representatives enable row level security;

-- PROFILES policies
create policy "Authenticated users read public profiles"
  on public.profiles for select
  to authenticated
  using (
    id = auth.uid()
    or public.is_staff(auth.uid())
    or coalesce((privacy_prefs ->> 'public_profile')::boolean, true) = true
  );

create policy "Users update own profile"
  on public.profiles for update
  to authenticated
  using (id = auth.uid())
  with check (id = auth.uid());

-- USER_ROLES policies (users can READ their own role, NEVER insert/update/delete it)
create policy "Users read own roles"
  on public.user_roles for select
  to authenticated
  using (user_id = auth.uid() or public.has_role(auth.uid(), 'super_admin'));

create policy "Only super_admin manages roles"
  on public.user_roles for all
  to authenticated
  using (public.has_role(auth.uid(), 'super_admin'))
  with check (public.has_role(auth.uid(), 'super_admin'));

-- REPORTS policies
create policy "Read visible reports or own or staff"
  on public.reports for select
  to authenticated
  using (
    (not is_hidden)
    or user_id = auth.uid()
    or public.is_staff(auth.uid())
  );

create policy "Citizens create own reports"
  on public.reports for insert
  to authenticated
  with check (user_id = auth.uid());

create policy "Owners or staff update reports"
  on public.reports for update
  to authenticated
  using (user_id = auth.uid() or public.is_staff(auth.uid()))
  with check (user_id = auth.uid() or public.is_staff(auth.uid()));

create policy "Owners or super_admin delete reports"
  on public.reports for delete
  to authenticated
  using (user_id = auth.uid() or public.has_role(auth.uid(), 'super_admin'));

-- COMMENTS policies (scoped to visible parent reports — no unrestricted USING (true))
create policy "Read comments on visible reports"
  on public.comments for select
  to authenticated
  using (
    exists (
      select 1 from public.reports r
      where r.id = comments.report_id
        and ((not r.is_hidden) or r.user_id = (select auth.uid()) or public.is_staff((select auth.uid())))
    )
  );

create policy "Users create own comments"
  on public.comments for insert
  to authenticated
  with check (user_id = (select auth.uid()));

create policy "Users update own comments"
  on public.comments for update
  to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

create policy "Users update or delete own comments or staff"
  on public.comments for delete
  to authenticated
  using (user_id = (select auth.uid()) or public.is_staff((select auth.uid())));

-- LIKES policies
create policy "Read likes on visible reports"
  on public.likes for select
  to authenticated
  using (
    user_id = (select auth.uid())
    or exists (select 1 from public.reports r where r.id = likes.report_id and not r.is_hidden)
  );

create policy "Users add own likes"
  on public.likes for insert
  to authenticated
  with check (user_id = (select auth.uid()));

create policy "Users remove own likes"
  on public.likes for delete
  to authenticated
  using (user_id = (select auth.uid()));

-- SAVED_REPORTS policies (strictly private bookmarks)
create policy "Users read own saved reports"
  on public.saved_reports for select
  to authenticated
  using (user_id = (select auth.uid()));

create policy "Users save own reports"
  on public.saved_reports for insert
  to authenticated
  with check (user_id = (select auth.uid()));

create policy "Users delete own saved reports"
  on public.saved_reports for delete
  to authenticated
  using (user_id = (select auth.uid()));

-- FOLLOWS policies
create policy "Users read follows involving them"
  on public.follows for select
  to authenticated
  using (follower_id = (select auth.uid()) or following_id = (select auth.uid()) or public.is_staff((select auth.uid())));

create policy "Users create own follows"
  on public.follows for insert
  to authenticated
  with check (follower_id = (select auth.uid()));

create policy "Users delete own follows"
  on public.follows for delete
  to authenticated
  using (follower_id = (select auth.uid()));

-- COMPLAINT_HISTORY policies
create policy "Read history for visible reports"
  on public.complaint_history for select
  to authenticated
  using (
    exists (
      select 1 from public.reports r
      where r.id = complaint_history.report_id
        and ((not r.is_hidden) or r.user_id = (select auth.uid()) or public.is_staff((select auth.uid())))
    )
  );

create policy "Staff or owner append history"
  on public.complaint_history for insert
  to authenticated
  with check (
    public.is_staff((select auth.uid()))
    or exists (
      select 1 from public.reports r
      where r.id = complaint_history.report_id
        and r.user_id = (select auth.uid())
    )
  );

-- REPRESENTATIVES policies
create policy "Authenticated users read representatives"
  on public.representatives for select
  to authenticated
  using (true);

create policy "Only super_admin manages representatives"
  on public.representatives for all
  to authenticated
  using (public.has_role((select auth.uid()), 'super_admin'))
  with check (public.has_role((select auth.uid()), 'super_admin'));

-- MESSAGES policies (strictly sender or receiver ONLY)
create policy "Participants read own messages"
  on public.messages for select
  to authenticated
  using (sender_id = auth.uid() or receiver_id = auth.uid());

create policy "Users send messages as themselves"
  on public.messages for insert
  to authenticated
  with check (sender_id = auth.uid());

-- NOTIFICATIONS policies (strictly recipient ONLY)
create policy "Users read own notifications"
  on public.notifications for select
  to authenticated
  using (user_id = auth.uid());

create policy "Users mark own notifications read"
  on public.notifications for update
  to authenticated
  using (user_id = auth.uid())
  with check (user_id = auth.uid());

-- AUDIT_LOGS policies (strictly staff read only; insert via service role / trigger)
create policy "Staff read audit logs"
  on public.audit_logs for select
  to authenticated
  using (public.is_staff(auth.uid()));
