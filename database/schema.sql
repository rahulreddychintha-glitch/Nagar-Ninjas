-- ============================================================================
-- Nagar Ninjas — Relational Database Schema (SQLite, PostgreSQL-compatible)
-- ============================================================================
-- Note: Uses standard SQL types and explicit foreign keys so migrating to
-- PostgreSQL only requires switching AUTOINCREMENT -> SERIAL / IDENTITY and
-- swapping the database connection adapter in database/database.py.
-- ============================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    username TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    profile_picture TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL,
    account_type TEXT NOT NULL DEFAULT 'citizen' CHECK (account_type IN ('citizen', 'admin')),
    is_verified_demo INTEGER NOT NULL DEFAULT 0,
    is_demo INTEGER NOT NULL DEFAULT 0,
    notification_prefs TEXT NOT NULL DEFAULT '{"likes":true,"comments":true,"status_updates":true,"messages":true,"announcements":true}',
    privacy_prefs TEXT NOT NULL DEFAULT '{"public_profile":true,"show_location":true,"allow_messages":true}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    complaint_code TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN (
        'Roads', 'Water', 'Electricity', 'Drainage',
        'Sanitation', 'Public Infrastructure', 'Other'
    )),
    image_paths TEXT NOT NULL DEFAULT '[]',
    video_path TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    additional_info TEXT NOT NULL DEFAULT '',
    latitude REAL,
    longitude REAL,
    duration_days INTEGER NOT NULL DEFAULT 3,
    people_affected TEXT NOT NULL DEFAULT 'dozens',
    safety_risk INTEGER NOT NULL DEFAULT 0,
    ai_priority_score REAL NOT NULL DEFAULT 0.0,
    ai_priority_band TEXT NOT NULL DEFAULT 'Low' CHECK (ai_priority_band IN ('Critical', 'High', 'Medium', 'Low')),
    ai_analysis TEXT NOT NULL DEFAULT '{}',
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN (
        'Pending', 'Under Review', 'Assigned',
        'Work in Progress', 'Resolved', 'Rejected'
    )),
    assigned_department TEXT NOT NULL DEFAULT '',
    internal_notes TEXT NOT NULL DEFAULT '',
    resolution_info TEXT NOT NULL DEFAULT '',
    is_demo INTEGER NOT NULL DEFAULT 0,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    comment_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS likes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    report_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, report_id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS saved_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    report_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, report_id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS follows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    follower_id INTEGER NOT NULL,
    following_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (follower_id, following_id),
    CHECK (follower_id != following_id),
    FOREIGN KEY (follower_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (following_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL,
    receiver_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (receiver_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    actor_id INTEGER,
    report_id INTEGER,
    notification_text TEXT NOT NULL,
    notification_type TEXT NOT NULL CHECK (notification_type IN (
        'submission', 'status_update', 'comment', 'like',
        'reply', 'message', 'announcement', 'follow'
    )),
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (actor_id) REFERENCES users (id) ON DELETE SET NULL,
    FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS complaint_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    previous_status TEXT,
    new_status TEXT NOT NULL,
    updated_by_id INTEGER,
    updated_by_name TEXT NOT NULL,
    department TEXT NOT NULL DEFAULT '',
    remarks TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE,
    FOREIGN KEY (updated_by_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS representatives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    department TEXT NOT NULL,
    location TEXT NOT NULL,
    ward TEXT NOT NULL,
    contact_email TEXT NOT NULL,
    office_hours TEXT NOT NULL,
    is_demo INTEGER NOT NULL DEFAULT 1
);

-- Indexes for fast feed, explore, analytics, and messaging queries
CREATE INDEX IF NOT EXISTS idx_reports_user_id ON reports (user_id);
CREATE INDEX IF NOT EXISTS idx_reports_category ON reports (category);
CREATE INDEX IF NOT EXISTS idx_reports_status ON reports (status);
CREATE INDEX IF NOT EXISTS idx_reports_priority ON reports (ai_priority_score DESC);
CREATE INDEX IF NOT EXISTS idx_reports_created ON reports (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_comments_report ON comments (report_id);
CREATE INDEX IF NOT EXISTS idx_likes_report ON likes (report_id);
CREATE INDEX IF NOT EXISTS idx_messages_pair ON messages (sender_id, receiver_id, created_at);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications (user_id, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_history_report ON complaint_history (report_id, created_at ASC);
