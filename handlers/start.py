### `handlers/start.py`
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from db.database import (
    get_or_create_user, get_alerts,
    get_match_stats, is_pro
)

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────
# Sample job card shown to new users
# Feels real, builds instant desire
# ─────────────────────────────────────────
SAMPLE_JOB = {
    "title":    "Senior Python Developer",
    "company":  "Stripe",
    "location": "Remote — Worldwide",
    "salary":   "$140,000 - $180,000",
    "tags":     "Python · Django · AWS · PostgreSQL",
    "source":   "RemoteOK",
    "posted":   "4 mins ago"
}


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user    = update.effective_user
    db_user = get_or_create_user(user.id, user.username)
    alerts  = get_alerts(user.id)
    is_new  = len(alerts) == 0

    if is_new:
        await _new_user_flow(update, context, db_user)
    else:
        await _returning_user_flow(update, context, db_user, alerts)


# ─────────────────────────────────────────
# New user flow
# ─────────────────────────────────────────

async def _new_user_flow(update, context, db_user):
    """
    Goal: get the user to create their first alert.

    Strategy:
    1. Show a real-looking job card immediately —
       make them feel what the bot delivers before
       asking them to do anything
    2. Explain the value in one line
    3. One button — no choices, no confusion
    """
    name = update.effective_user.first_name or "there"

    # Step 1 — show sample job card first
    # This lands before any explanation copy
    # Seeing is more convincing than reading
    sample_text = (
        f"⚡ <b>New Match — just now</b>\n\n"
        f"💼 <b>{SAMPLE_JOB['title']}</b>\n"
        f"🏢 {SAMPLE_JOB['company']}\n"
        f"🌍 {SAMPLE_JOB['location']}\n"
        f"💰 {SAMPLE_JOB['salary']}\n"
        f"🏷 {SAMPLE_JOB['tags']}\n"
        f"⏰ Posted {SAMPLE_JOB['posted']}\n"
        f"📌 {SAMPLE_JOB['source']}"
    )

    await update.message.reply_text(
        sample_text,
        parse_mode="HTML"
    )

    # Step 2 — hook message right after the card
    # Short, punchy, one ask
    await update.message.reply_text(
        f"👋 Hey {name}.\n\n"
        f"That's what JobRadar delivers — the moment "
        f"a job matching your skills posts anywhere on "
        f"the internet, you get it here in Telegram "
        f"<b>before anyone else applies.</b>\n\n"
        f"✅ 7-day Pro trial active — no card needed.\n\n"
        f"👇 Tell me what kind of work you're looking for:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🔍 Set Up My First Alert",
                callback_data="new_alert"
            )],
            [InlineKeyboardButton(
                "📖 How it works",
                callback_data="how_it_works"
            )]
        ])
    )


# ─────────────────────────────────────────
# Returning user flow
# ─────────────────────────────────────────

async def _returning_user_flow(update, context, db_user, alerts):
    """
    Goal: keep the user engaged and remind them
    of the value they are getting.

    Strategy:
    1. Show live stats — matches found, jobs waiting
    2. Surface any unread matches immediately
    3. Quick actions without needing to remember commands
    """
    user_id   = update.effective_user.id
    pro       = is_pro(user_id)
    plan_text = (
        "✅ Pro (Trial)" if db_user["plan"] == "trial" else
        "✅ Pro"         if pro                         else
        "🆓 Free"
    )

    # Aggregate match stats across all alerts
    total_matches   = 0
    unread_matches  = 0

    for alert in alerts:
        stats          = get_match_stats(alert["id"])
        total_matches += stats["total"]
        unread_matches += stats["delivered"] - stats["seen"]

    unread_matches = max(0, unread_matches)

    # Build alert summary lines
    alert_lines = []
    for alert in alerts[:3]:  # show max 3 to keep message tight
        stats        = get_match_stats(alert["id"])
        label        = alert["label"] or alert["keywords"]
        week_matches = stats["total"]
        alert_lines.append(
            f"🔔 <b>{label}</b> — "
            f"{week_matches} match{'es' if week_matches != 1 else ''}"
        )

    hidden_alerts = len(alerts) - 3
    if hidden_alerts > 0:
        alert_lines.append(f"<i>+{hidden_alerts} more alert(s)</i>")

    alerts_block = "\n".join(alert_lines) if alert_lines else ""

    # Unread matches badge
    unread_line = ""
    if unread_matches > 0:
        unread_line = (
            f"\n\n📬 <b>{unread_matches} unread "
            f"match{'es' if unread_matches != 1 else ''} "
            f"waiting for you.</b>"
        )

    await update.message.reply_text(
        f"👋 Welcome back!\n\n"
        f"📦 Plan: <b>{plan_text}</b>\n"
        f"🔔 Active alerts: <b>{len(alerts)}</b>\n"
        f"📊 Total matches found: <b>{total_matches}</b>\n\n"
        f"{alerts_block}"
        f"{unread_line}",
        parse_mode="HTML",
        reply_markup=_returning_keyboard(pro, unread_matches)
    )


def _returning_keyboard(
    pro: bool, unread_matches: int
) -> InlineKeyboardMarkup:
    """
    Build the returning user action keyboard.
    Surfaces the most relevant action first based
    on whether unread matches are waiting.
    """
    buttons = []

    # Most important action first
    if unread_matches > 0:
        buttons.append([
            InlineKeyboardButton(
                f"📬 View {unread_matches} New Match"
                f"{'es' if unread_matches != 1 else ''}",
                callback_data="view_matches"
            )
        ])

    # Core actions
    buttons.append([
        InlineKeyboardButton(
            "➕ New Alert", callback_data="new_alert"
        ),
        InlineKeyboardButton(
            "📋 My Alerts", callback_data="my_alerts"
        ),
    ])

    buttons.append([
        InlineKeyboardButton(
            "🔍 Browse Recent Jobs", callback_data="browse_jobs"
        ),
    ])

    # Upgrade nudge for free users
    if not pro:
        buttons.append([
            InlineKeyboardButton(
                "⭐ Upgrade — Get Instant Delivery",
                callback_data="upgrade"
            )
        ])

    return InlineKeyboardMarkup(buttons)


# ─────────────────────────────────────────
# How it works callback
# ─────────────────────────────────────────

async def how_it_works_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()
    await query.message.reply_text(
        "📖 <b>How JobRadar works</b>\n\n"
        "1️⃣ <b>You set a keyword alert</b>\n"
        "    e.g. 'Python developer', 'React', "
        "'Data Scientist'\n\n"
        "2️⃣ <b>We scan 6 job boards every 15 minutes</b>\n"
        "    RemoteOK · We Work Remotely · Hacker News\n"
        "    Arbeitnow · RemoteHub · Jobicy\n\n"
        "3️⃣ <b>The moment a match posts — you get it</b>\n"
        "    Pro users: instant alert in Telegram\n"
        "    Free users: daily digest at 8AM\n\n"
        "4️⃣ <b>Tap Apply Now directly from Telegram</b>\n"
        "    No job board logins. No inbox noise.\n\n"
        "─────────────────────────\n"
        "⭐ <b>Pro unlocks:</b>\n"
        "⚡ Instant delivery — not daily\n"
        "🔍 Exclude keywords — filter out noise\n"
        "💰 Salary minimum filter\n"
        "👁 Seen tracking — no repeats\n"
        "➕ Unlimited alerts\n"
        "─────────────────────────\n\n"
        "Your 7-day trial gives you full Pro access "
        "right now. 👇",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🔍 Set Up My First Alert",
                callback_data="new_alert"
            )],
            [InlineKeyboardButton(
                "⭐ Upgrade to Pro",
                callback_data="upgrade"
            )]
        ])
    )


# ─────────────────────────────────────────
# Quick action callbacks
# ─────────────────────────────────────────

async def view_matches_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Triggered from 'View N New Matches' button."""
    query   = update.callback_query
    user_id = query.from_user.id
    await query.answer()

    from db.database import get_alerts, get_undelivered_matches
    from notifications.delivery import _build_job_card

    alerts  = get_alerts(user_id)
    found   = False

    for alert in alerts:
        matches = get_undelivered_matches(alert["id"])
        if not matches:
            continue

        found = True
        for match in matches[:5]:
            job   = dict(match)
            text, keyboard = _build_job_card(
                job, dict(alert), instant=False
            )
            await query.message.reply_text(
                text,
                parse_mode="HTML",
                reply_markup=keyboard,
                disable_web_page_preview=True
            )
            # Small delay between cards
            import asyncio
            await asyncio.sleep(0.3)

    if not found:
        await query.message.reply_text(
            "📭 No new matches right now.\n\n"
            "I'll alert you the moment something comes in."
        )


async def browse_jobs_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Show the 5 most recently fetched jobs
    regardless of alert matching.
    Gives users something to engage with
    even before their first alert fires.
    """
    query = update.callback_query
    await query.answer()

    from db.database import get_recent_jobs
    from notifications.delivery import _build_job_card

    jobs = get_recent_jobs(limit=5)

    if not jobs:
        await query.message.reply_text(
            "🔄 Fetching fresh jobs now — "
            "check back in a minute!"
        )
        return

    await query.message.reply_text(
        "🔍 <b>Latest Remote Jobs</b>\n"
        "<i>Updated every 15 minutes</i>",
        parse_mode="HTML"
    )

    # Fake an alert for card formatting
    dummy_alert = {"label": "Latest Jobs", "keywords": ""}

    for job in jobs:
        text, keyboard = _build_job_card(
            dict(job), dummy_alert, instant=False
        )
        await query.message.reply_text(
            text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True
        )
        import asyncio
        await asyncio.sleep(0.3)


async def my_alerts_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Shortcut to /myalerts from start menu."""
    query = update.callback_query
    await query.answer()
    from handlers.alerts import list_alerts
    await list_alerts(query, context)


async def quick_upgrade_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Shortcut to upgrade from start menu."""
    query = update.callback_query
    await query.answer()
    from handlers.payments import upgrade
    await upgrade(query, context)
