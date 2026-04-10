### `notifications/delivery.py`
import logging
import asyncio
from datetime import datetime, timezone
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError

from db.database import (
    get_job, get_alert, get_user,
    mark_delivered, mark_seen,
    get_undelivered_matches, is_pro
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Main entry points
# ─────────────────────────────────────────

async def deliver_matches(bot, match_result) -> int:
    """
    Called by scheduler after each match cycle.
    Delivers matched jobs to Pro users instantly.
    Free users have their matches queued — they
    receive them via the daily digest instead.

    Returns count of messages successfully sent.
    """
    sent  = 0
    tasks = []

    for match in match_result.matches:
        user_id  = match["user_id"]
        alert_id = match["alert_id"]
        job_id   = match["job_id"]
        pro      = match["is_pro"]

        # Free users — skip instant delivery
        # their matches are already in DB for digest
        if not pro:
            continue

        tasks.append(
            _deliver_single(
                bot, user_id, alert_id, job_id
            )
        )

    # Deliver to Pro users concurrently
    # but rate-limit to avoid Telegram flood limits
    results = await _batch_send(tasks, batch_size=25)
    sent    = sum(1 for r in results if r is True)

    logger.info(f"Delivery: sent {sent} instant messages to Pro users")
    return sent


async def deliver_digest(bot, alert: dict, user_id: int) -> bool:
    """
    Called by scheduler daily digest job.
    Sends all undelivered matches for one alert
    as a single batched message to a free user.

    Returns True if a message was sent.
    """
    try:
        matches = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: get_undelivered_matches(alert["id"])
        )

        if not matches:
            return False

        # Build digest message
        text, keyboard = _build_digest_card(alert, matches)

        await bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True
        )

        # Mark all as delivered
        loop = asyncio.get_event_loop()
        for match in matches:
            await loop.run_in_executor(
                None,
                lambda m=match: mark_delivered(m["id"])
            )

        logger.info(
            f"Digest: delivered {len(matches)} matches "
            f"to user {user_id} for alert {alert['id']}"
        )
        return True

    except TelegramError as e:
        logger.warning(
            f"Digest: Telegram error for user {user_id}: {e}"
        )
        return False
    except Exception as e:
        logger.error(
            f"Digest: unexpected error for user {user_id}: {e}",
            exc_info=True
        )
        return False


# ─────────────────────────────────────────
# Single job delivery
# ─────────────────────────────────────────

async def _deliver_single(
    bot, user_id: int, alert_id: int, job_id: int
) -> bool:
    """
    Deliver one job card to one Pro user.
    Marks the match as delivered and the job as seen.
    Returns True on success, False on any failure.
    """
    try:
        loop  = asyncio.get_event_loop()
        job   = await loop.run_in_executor(None, lambda: get_job(job_id))
        alert = await loop.run_in_executor(None, lambda: get_alert(alert_id))

        if not job or not alert:
            return False

        text, keyboard = _build_job_card(job, alert, instant=True)

        await bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True
        )

        # Mark delivered and seen
        await loop.run_in_executor(
            None,
            lambda: _mark_match_delivered(alert_id, job_id)
        )
        await loop.run_in_executor(
            None,
            lambda: mark_seen(user_id, job_id)
        )

        return True

    except TelegramError as e:
        # User blocked bot or chat not found
        logger.warning(
            f"Delivery: Telegram error "
            f"user={user_id} job={job_id}: {e}"
        )
        return False
    except Exception as e:
        logger.error(
            f"Delivery: error user={user_id} "
            f"job={job_id}: {e}",
            exc_info=True
        )
        return False


# ─────────────────────────────────────────
# Message builders
# ─────────────────────────────────────────

def _build_job_card(
    job, alert, instant: bool = True
) -> tuple[str, InlineKeyboardMarkup]:
    """
    Build a single job card message for instant Pro delivery.

    Format:
    ──────────────────────────
    💼 Senior Python Developer
    🏢 Stripe
    🌍 Remote — Worldwide
    💰 $120k - $160k
    🏷 Python · Django · AWS
    ⏰ Posted 12 mins ago
    📌 RemoteOK
    🔔 Alert: Backend Jobs
    ──────────────────────────
    [ 🔗 Apply Now ]  [ 👁 Mark Seen ]
    """
    job   = dict(job)
    alert = dict(alert)

    title   = job.get("title")   or "Untitled"
    company = job.get("company") or "Unknown Company"
    url     = job.get("url")     or ""

    # Location
    location_str = job.get("location") or "Remote"

    # Salary
    salary_str = job.get("salary")
    salary_line = f"💰 {salary_str}\n" if salary_str else ""

    # Tags — format as "Python · Django · AWS"
    tags_str  = job.get("tags") or ""
    tags_line = ""
    if tags_str:
        tags      = [t.strip() for t in tags_str.split(",") if t.strip()]
        tags_line = f"🏷 {' · '.join(tags[:5])}\n"

    # Posted time — relative
    posted_line = _relative_posted(job.get("posted_at"))

    # Source label
    source_labels = {
        "remoteok":       "RemoteOK",
        "weworkremotely": "We Work Remotely",
        "hackernews":     "Hacker News",
        "arbeitnow":      "Arbeitnow",
        "remotehub":      "RemoteHub",
        "jobicy":         "Jobicy",
    }
    source      = job.get("source") or ""
    source_name = source_labels.get(source, source.title())

    # Alert label
    alert_label = alert.get("label") or alert.get("keywords") or "Alert"

    # Badge for instant delivery
    badge = "⚡ <b>New Match</b>\n\n" if instant else ""

    text = (
        f"{badge}"
        f"💼 <b>{title}</b>\n"
        f"🏢 {company}\n"
        f"🌍 {location_str}\n"
        f"{salary_line}"
        f"{tags_line}"
        f"{posted_line}"
        f"📌 {source_name}\n"
        f"🔔 Alert: <i>{alert_label}</i>"
    )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔗 Apply Now",  url=url),
            InlineKeyboardButton(
                "👁 Mark Seen",
                callback_data=f"seen_{job['id']}"
            )
        ]
    ])

    return text, keyboard


def _build_digest_card(
    alert: dict, matches: list
) -> tuple[str, InlineKeyboardMarkup]:
    """
    Build a digest message for free users.
    Shows up to 5 jobs in one message with apply links.

    Format:
    ──────────────────────────────────────
    📬 Daily Digest — Backend Jobs
    5 new matches today

    1. Senior Python Dev @ Stripe → Apply
    2. Backend Engineer @ Notion  → Apply
    3. ...

    ⭐ Upgrade for instant delivery
    ──────────────────────────────────────
    """
    alert       = dict(alert)
    alert_label = alert.get("label") or alert.get("keywords") or "Alert"
    count       = len(matches)
    display     = matches[:5]   # show max 5 in digest
    hidden      = count - len(display)

    lines = [
        f"📬 <b>Daily Digest — {alert_label}</b>\n"
        f"<i>{count} new match{'es' if count != 1 else ''} today</i>\n"
    ]

    for i, match in enumerate(display, 1):
        title   = match.get("title")   or "Untitled"
        company = match.get("company") or "Unknown"
        url     = match.get("url")     or ""
        salary  = match.get("salary")
        salary_suffix = f" · {salary}" if salary else ""

        lines.append(
            f"{i}. <b>{title}</b> @ {company}"
            f"{salary_suffix}\n"
            f"   <a href='{url}'>🔗 Apply Now</a>\n"
        )

    if hidden > 0:
        lines.append(
            f"\n<i>+{hidden} more match{'es' if hidden != 1 else ''} "
            f"not shown.</i>\n"
        )

    # Upsell nudge for free users
    lines.append(
        "\n⭐ <i>Get instant delivery the moment "
        "jobs are posted — upgrade to Pro.</i>"
    )

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "⭐ Instant Delivery → Upgrade",
            callback_data="upgrade"
        )
    ]])

    return "\n".join(lines), keyboard


# ─────────────────────────────────────────
# Utilities
# ─────────────────────────────────────────

def _relative_posted(posted_at: str | None) -> str:
    """
    Convert ISO 8601 posted_at to a relative time string.
    e.g. "Posted 12 mins ago" or "Posted 2 days ago"
    Returns empty string if posted_at is None.
    """
    if not posted_at:
        return ""
    try:
        # Handle both naive and timezone-aware strings
        if posted_at.endswith("Z"):
            posted_at = posted_at[:-1] + "+00:00"
        dt   = datetime.fromisoformat(posted_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now  = datetime.now(tz=timezone.utc)
        diff = now - dt
        secs = int(diff.total_seconds())

        if secs < 60:
            return "⏰ Posted just now\n"
        if secs < 3600:
            m = secs // 60
            return f"⏰ Posted {m} min{'s' if m != 1 else ''} ago\n"
        if secs < 86400:
            h = secs // 3600
            return f"⏰ Posted {h} hour{'s' if h != 1 else ''} ago\n"
        d = secs // 86400
        return f"⏰ Posted {d} day{'s' if d != 1 else ''} ago\n"

    except Exception:
        return ""


def _mark_match_delivered(alert_id: int, job_id: int):
    """
    Find the match record by alert_id + job_id
    and mark it as delivered.
    """
    from db.database import get_conn
    conn = get_conn()
    c    = conn.cursor()
    c.execute(
        """UPDATE matches SET delivered = 1,
           delivered_at = datetime('now')
           WHERE alert_id = ? AND job_id = ?""",
        (alert_id, job_id)
    )
    conn.commit()
    conn.close()


async def _batch_send(
    tasks: list, batch_size: int = 25
) -> list:
    """
    Execute async tasks in batches to respect
    Telegram's rate limit of 30 messages/second.
    Adds a 1-second pause between batches.
    """
    results = []
    for i in range(0, len(tasks), batch_size):
        batch   = tasks[i:i + batch_size]
        batch_results = await asyncio.gather(
            *batch, return_exceptions=True
        )
        for r in batch_results:
            if isinstance(r, Exception):
                results.append(False)
            else:
                results.append(r)

        # Pause between batches to stay under rate limit
        if i + batch_size < len(tasks):
            await asyncio.sleep(1)

    return results
