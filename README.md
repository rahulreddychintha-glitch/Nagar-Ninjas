# Nagar Ninjas — AI-Powered Civic Issue Reporting & Monitoring Platform

> **Core Vision:** *Every civic problem deserves visibility, accountability, and action.*

**Nagar Ninjas** is a modern, Instagram-inspired full-stack web application built with **HTML5, CSS3, Vanilla JavaScript, Python (Flask), SQLite**, and a transparent **7-factor AI Prioritisation Engine**.

---

## Features Implemented

- **Instagram-Inspired Responsive UI**: Clean light theme, desktop sidebar navigation, mobile bottom navigation bar, category Stories strip, double-tap heart burst animation, rounded cards, and original Nagar Ninjas branding.
- **Home Feed**: Latest, AI Critical, Trending, and Nearby civic reports with likes/supports, inline comments, saves, shares, and complaint tracking links.
- **Reels (`/reels`)**: Full-screen vertical snap-scrolling HTML5 video feed with category filtering, autoplay via `IntersectionObserver`, mute toggle, likes, saves, follows, and share.
- **Search / Explore (`/explore`)**: Search across issues, locations, `@usernames`, complaint IDs, and local representatives (clearly marked sample directory).
- **Create Report (`/create`)**: Multi-image upload (up to 5 photos, 10 MB each), optional video upload for Reels (50 MB max), browser Geolocation API detection with manual fallback, and **live AI Priority Preview** before submitting.
- **Messages (`/messages`)**: Instagram-DM-inspired local messaging between registered users with unread indicators and polling.
- **Notifications (`/notifications`)**: Alerts for complaint submissions, status updates, comments, likes, follows, messages, and civic announcements.
- **Profile (`/profile`) & Settings (`/settings`)**: Stats (Reports, Resolved, Active, Followers, Following), tabs (**Posts, Reels, Saved, My Complaints**), profile editing, password change, and `LocalStorage`-backed UI preferences.
- **Admin & AI Monitoring Dashboard (`/admin`)**: Role-protected dashboard with KPI cards, **Chart.js** category/location analytics, priority-sorted complaint queue, status updates (`Pending` → `Under Review` → `Assigned` → `Work in Progress` → `Resolved` / `Rejected` with reason), department assignment, internal notes, and moderation toggle.

---

## Authentication Setup (Supabase Auth)

Demo authentication and hardcoded passwords have been completely removed. Authentication is powered exclusively by **Supabase Auth**.

1. **Create a Supabase project** at [https://supabase.com](https://supabase.com).
2. **Apply the database schema & RLS policies**: Open the Supabase **SQL Editor** and run `database/supabase_schema.sql`. This creates `public.profiles`, `public.user_roles`, the `handle_new_user()` trigger, and strict Row Level Security (RLS) policies on all tables.
3. **Configure Authentication Redirect URLs** in Supabase **Authentication → URL Configuration**:
   - Site URL: `http://127.0.0.1:5000` (or your production domain)
   - Additional Redirect URLs: `http://127.0.0.1:5000/login`, `http://127.0.0.1:5000/reset-password`
4. **Enable Email Confirmation** in **Authentication → Providers → Email**.
5. **Set environment variables** (copy `.env.example` to `.env` or export them in your shell — never commit real secrets):
   - `SUPABASE_URL`
   - `SUPABASE_ANON_KEY` (or `SUPABASE_PUBLISHABLE_KEY`)
   - `SUPABASE_SERVICE_ROLE_KEY` *(server-side only — required only for permanent account deletion in Supabase Auth)*
   - `SECRET_KEY` *(strong random secret for Flask signed HttpOnly session cookies)*
6. **Assign elevated roles securely** via Supabase SQL Editor (users can never self-assign roles):
   ```sql
   insert into public.user_roles (user_id, role)
   values ('<USER_AUTH_UUID>', 'super_admin');
   ```

---

## Quick Start

```powershell
cd nagar-ninjas
pip install -r requirements.txt
# Export SUPABASE_URL, SUPABASE_ANON_KEY, SECRET_KEY
python app.py
```

Open **http://127.0.0.1:5000** in your browser. Sample civic issue records may remain visible for authenticated users, but all demo login accounts are locked and cannot authenticate.

---

## Database Architecture

The relational schema in `database/schema.sql` uses standard SQL tables (`users`, `reports`, `comments`, `likes`, `saved_reports`, `follows`, `messages`, `notifications`, `complaint_history`, `representatives`) with explicit foreign keys and indexes. It runs on SQLite locally (`instance/nagar_ninjas.db`) and is structured for straightforward migration to PostgreSQL.

> **Note:** Browser `LocalStorage` is used strictly for local UI preferences (like default Reel mute state), never as a shared database between users.

---

## Explainable AI Prioritisation Engine (`ai_engine/`)

The engine (`rules-v1.0.0`) computes a deterministic **0–100 urgency score** using 7 transparent factors:

1. **Issue Severity (24%)** — category baseline + description indicators
2. **Public Safety Risk (24%)** — hazard keywords + reporter safety flag
3. **People Affected (14%)** — estimated community reach
4. **Duration Unresolved (9%)** — days ongoing extracted from input/text
5. **Evidence Completeness (7%)** — attached photos, video metadata, GPS, detail length *(never claims video content understanding)*
6. **Location Importance (10%)** — proximity to schools, hospitals, junctions, markets
7. **Independent Reports (12%)** — token/bigram Jaccard duplicate detection across reports

**Priority Bands:** `Critical (90–100)` • `High (75–89)` • `Medium (50–74)` • `Low (0–49)`.

All AI scores serve as triage decision support only and never automatically reject complaints.
