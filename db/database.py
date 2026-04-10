##db/database.py
import sqlite3
from datetime import datetime, timedelta
from config import DB_PATH


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()

    c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id      INTEGER PRIMARY KEY,
            username     TEXT,
            plan         TEXT DEFAULT 'free',
            trial_expires TEXT,
            activated_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS alerts (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id          INTEGER NOT NULL,
            label            TEXT,
            keywords         TEXT NOT NULL,
            location         TEXT,
            remote_only      INTEGER DEFAULT 1,
            job_type         TEXT,
            salary_min       INTEGER,
            exclude_keywords TEXT,
            active           INTEGER DEFAULT 1,
            created_at       TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS jobs (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source      TEXT NOT NULL,
            external_id TEXT NOT NULL,
            title       TEXT,
            company     TEXT,
            location    TEXT,
            url         TEXT,
            tags        TEXT,
            salary      TEXT,
            salary_min  INTEGER,
            remote      INTEGER DEFAULT 0,
            job_type    TEXT,
            description TEXT,
            posted_at   TEXT,
            fetched_at  TEXT DEFAULT (datetime('now')),
            UNIQUE(source, external_id)
        );

        CREATE TABLE IF NOT EXISTS matches (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id     INTEGER NOT NULL,
            job_id       INTEGER NOT NULL,
            delivered    INTEGER DEFAULT 0,
            seen         INTEGER DEFAULT 0,
            delivered_at TEXT,
            UNIQUE(alert_id, job_id),
            FOREIGN KEY (alert_id) REFERENCES alerts(id),
            FOREIGN KEY (job_id)   REFERENCES jobs(id)
        );

        CREATE TABLE IF NOT EXISTS seen_jobs (
            user_id  INTEGER NOT NULL,
            job_id   INTEGER NOT NULL,
            seen_at  TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (user_id, job_id),
            FOREIGN KEY (user_id) REFERENCES users(user_id),
            FOREIGN KEY (job_id)  REFERENCES jobs(id)
        );
    """)
    conn.commit()

    # Safe migrations for existing deployments
    migrations = [
        "ALTER TABLE alerts ADD COLUMN label TEXT",
        "ALTER TABLE alerts ADD COLUMN job_type TEXT",
        "ALTER TABLE alerts ADD COLUMN salary_min INTEGER",
        "ALTER TABLE alerts ADD COLUMN exclude_keywords TEXT",
        "ALTER TABLE jobs ADD COLUMN salary_min INTEGER",
        "ALTER TABLE jobs ADD COLUMN remote INTEGER DEFAULT 0",
        "ALTER TABLE jobs ADD COLUMN job_type TEXT",
        "ALTER TABLE jobs ADD COLUMN description TEXT",
        "ALTER TABLE alerts ADD COLUMN label TEXT",
        "ALTER TABLE alerts ADD COLUMN job_type TEXT",
        "ALTER TABLE alerts ADD COLUMN salary_min INTEGER",
        "ALTER TABLE alerts ADD COLUMN exclude_keywords TEXT",
        "ALTER TABLE jobs ADD COLUMN salary_min INTEGER",
        "ALTER TABLE jobs ADD COLUMN remote INTEGER DEFAULT 0",
        "ALTER TABLE jobs ADD COLUMN job_type TEXT",
        "ALTER TABLE jobs ADD COLUMN description TEXT",
        "ALTER TABLE users ADD COLUMN pro_expires TEXT", 

    ]
    for sql in migrations:
        try:
            c.execute(sql)
            conn.commit()
        except Exception:
            pass  # Column already exists — safe to skip

    conn.close()


# ─────────────────────────────────────────
# User helpers
# ─────────────────────────────────────────

def get_or_create_user(user_id: int, username: str = None) -> sqlite3.Row:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    user = c.fetchone()
    if not user:
        trial_expires = (datetime.now() + timedelta(days=7)).isoformat()
        c.execute(
            """INSERT INTO users (user_id, username, plan, trial_expires)
               VALUES (?, ?, 'trial', ?)""",
            (user_id, username, trial_expires)
        )
        conn.commit()
        c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        user = c.fetchone()
    conn.close()
    return user


def get_user(user_id: int) -> sqlite3.Row:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    user = c.fetchone()
    conn.close()
    return user


def upgrade_user(user_id: int, plan: str):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "UPDATE users SET plan = ? WHERE user_id = ?",
        (plan, user_id)
    )
    conn.commit()
    conn.close()


def downgrade_user(user_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "UPDATE users SET plan = 'free' WHERE user_id = ?",
        (user_id,)
    )
    conn.commit()
    conn.close()


def is_pro(user_id: int) -> bool:
    user = get_user(user_id)
    if not user:
        return False
    if user["plan"] == "pro":
        return True
    if user["plan"] == "trial":
        if user["trial_expires"] and datetime.now().isoformat() < user["trial_expires"]:
            return True
    return False


def get_expired_trials() -> list:
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT * FROM users
           WHERE plan = 'trial'
           AND trial_expires < datetime('now')"""
    )
    rows = c.fetchall()
    conn.close()
    return rows


def get_all_active_users() -> list:
    """Return all users who have at least one active alert."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT DISTINCT u.* FROM users u
           INNER JOIN alerts a ON a.user_id = u.user_id
           WHERE a.active = 1"""
    )
    rows = c.fetchall()
    conn.close()
    return rows


# ─────────────────────────────────────────
# Alert helpers
# ─────────────────────────────────────────

def add_alert(
    user_id: int,
    keywords: str,
    label: str = None,
    location: str = None,
    remote_only: bool = True,
    job_type: str = None,
    salary_min: int = None,
    exclude_keywords: str = None
) -> int:
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """INSERT INTO alerts
           (user_id, label, keywords, location, remote_only,
            job_type, salary_min, exclude_keywords)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, label, keywords, location, int(remote_only),
         job_type, salary_min, exclude_keywords)
    )
    alert_id = c.lastrowid
    conn.commit()
    conn.close()
    return alert_id


def get_alerts(user_id: int) -> list:
    """Return all active alerts for a user."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT * FROM alerts WHERE user_id = ? AND active = 1",
        (user_id,)
    )
    rows = c.fetchall()
    conn.close()
    return rows


def get_alert(alert_id: int) -> sqlite3.Row:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,))
    row = c.fetchone()
    conn.close()
    return row


def get_all_active_alerts() -> list:
    """Return every active alert across all users — used by matcher."""
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM alerts WHERE active = 1")
    rows = c.fetchall()
    conn.close()
    return rows


def count_alerts(user_id: int) -> int:
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT COUNT(*) FROM alerts WHERE user_id = ? AND active = 1",
        (user_id,)
    )
    count = c.fetchone()[0]
    conn.close()
    return count


def delete_alert(alert_id: int, user_id: int):
    """Soft delete — preserves match history."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "UPDATE alerts SET active = 0 WHERE id = ? AND user_id = ?",
        (alert_id, user_id)
    )
    conn.commit()
    conn.close()


def update_alert(alert_id: int, user_id: int, **kwargs):
    """Update any alert fields dynamically."""
    if not kwargs:
        return
    fields = ", ".join(f"{k} = ?" for k in kwargs)
    values = list(kwargs.values()) + [alert_id, user_id]
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        f"UPDATE alerts SET {fields} WHERE id = ? AND user_id = ?",
        values
    )
    conn.commit()
    conn.close()


def alert_label_exists(user_id: int, label: str) -> bool:
    """Prevent duplicate alert labels per user."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT COUNT(*) FROM alerts
           WHERE user_id = ? AND label = ? AND active = 1""",
        (user_id, label)
    )
    count = c.fetchone()[0]
    conn.close()
    return count > 0


# ─────────────────────────────────────────
# Job helpers
# ─────────────────────────────────────────

def insert_job(
    source: str,
    external_id: str,
    title: str,
    company: str,
    location: str,
    url: str,
    tags: str = None,
    salary: str = None,
    salary_min: int = None,
    remote: bool = False,
    job_type: str = None,
    description: str = None,
    posted_at: str = None
) -> int | None:
    """
    Insert a new job. Returns the row id if inserted,
    None if it already exists (deduplication).
    """
    conn = get_conn()
    c = conn.cursor()
    try:
        c.execute(
            """INSERT INTO jobs
               (source, external_id, title, company, location,
                url, tags, salary, salary_min, remote, job_type,
                description, posted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (source, external_id, title, company, location,
             url, tags, salary, salary_min, int(remote), job_type,
             description, posted_at)
        )
        job_id = c.lastrowid
        conn.commit()
        return job_id
    except sqlite3.IntegrityError:
        # UNIQUE(source, external_id) violation — already exists
        return None
    finally:
        conn.close()


def get_job(job_id: int) -> sqlite3.Row:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
    row = c.fetchone()
    conn.close()
    return row


def job_exists(source: str, external_id: str) -> bool:
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT COUNT(*) FROM jobs WHERE source = ? AND external_id = ?",
        (source, external_id)
    )
    count = c.fetchone()[0]
    conn.close()
    return count > 0


def get_recent_jobs(limit: int = 100) -> list:
    """Fetch most recently added jobs — used by matcher after each fetch."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT * FROM jobs ORDER BY fetched_at DESC LIMIT ?",
        (limit,)
    )
    rows = c.fetchall()
    conn.close()
    return rows


# ─────────────────────────────────────────
# Match helpers
# ─────────────────────────────────────────

def insert_match(alert_id: int, job_id: int) -> bool:
    """
    Insert a match. Returns True if inserted,
    False if already exists.
    """
    conn = get_conn()
    c = conn.cursor()
    try:
        c.execute(
            "INSERT INTO matches (alert_id, job_id) VALUES (?, ?)",
            (alert_id, job_id)
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def get_undelivered_matches(alert_id: int) -> list:
    """Fetch all undelivered matches for an alert — used by digest."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT m.*, j.title, j.company, j.location, j.url,
                  j.tags, j.salary, j.remote, j.posted_at
           FROM matches m
           JOIN jobs j ON j.id = m.job_id
           WHERE m.alert_id = ? AND m.delivered = 0
           ORDER BY j.fetched_at DESC""",
        (alert_id,)
    )
    rows = c.fetchall()
    conn.close()
    return rows


def mark_delivered(match_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """UPDATE matches SET delivered = 1,
           delivered_at = datetime('now')
           WHERE id = ?""",
        (match_id,)
    )
    conn.commit()
    conn.close()


def mark_seen(user_id: int, job_id: int):
    conn = get_conn()
    c = conn.cursor()
    try:
        c.execute(
            "INSERT INTO seen_jobs (user_id, job_id) VALUES (?, ?)",
            (user_id, job_id)
        )
        conn.commit()
    except sqlite3.IntegrityError:
        pass  # Already marked seen
    finally:
        conn.close()


def has_seen(user_id: int, job_id: int) -> bool:
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT COUNT(*) FROM seen_jobs WHERE user_id = ? AND job_id = ?",
        (user_id, job_id)
    )
    count = c.fetchone()[0]
    conn.close()
    return count > 0


def get_match_stats(alert_id: int) -> dict:
    """Summary stats for an alert — used in /myalerts and weekly digest."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT
               COUNT(*)                                          as total,
               SUM(CASE WHEN delivered = 1 THEN 1 ELSE 0 END)  as delivered,
               SUM(CASE WHEN seen = 1 THEN 1 ELSE 0 END)       as seen
           FROM matches WHERE alert_id = ?""",
        (alert_id,)
    )
    row = c.fetchone()
    conn.close()
    return {
        "total":     row["total"]     or 0,
        "delivered": row["delivered"] or 0,
        "seen":      row["seen"]      or 0
    }


def get_weekly_match_count(alert_id: int) -> int:
    """How many matches fired in the last 7 days."""
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT COUNT(*) FROM matches
           WHERE alert_id = ?
           AND delivered_at >= datetime('now', '-7 days')""",
        (alert_id,)
    )
    count = c.fetchone()[0]
    conn.close()
    return count
