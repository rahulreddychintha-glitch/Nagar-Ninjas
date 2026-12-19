-- ============================================================================
-- Migration 001: Relax public.profiles username CHECK constraint
-- ============================================================================
-- Run this safely in Supabase Dashboard -> SQL Editor.
-- Preserves all existing rows, triggers, tables, and RLS policies.
-- ============================================================================

alter table public.profiles
  drop constraint if exists profiles_username_check;

alter table public.profiles
  add constraint profiles_username_check
  check (char_length(trim(username)) between 1 and 50);

-- Verify the updated constraint definition
select conname, pg_get_constraintdef(oid) as definition
from pg_constraint
where conrelid = 'public.profiles'::regclass
  and contype = 'c';
