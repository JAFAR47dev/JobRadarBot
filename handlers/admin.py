### `handlers/admin.py`
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ContextTypes, ConversationHandler,
    MessageHandler, CallbackQueryHandler,
    CommandHandler, filters
)
from db.database import (
    get_conn, upgrade_user, downgrade_user,
    get_user, get_or_create_user
)
from config import ADMIN_IDS

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Conversation states
# ─────────────────────────────────────────
(
    BROADCAST_ALL_MSG,
    BROADCAST_TARGET_IDS,
    BROADCAST_TARGET_MSG,
    PLAN_TARGET_IDS,
    PLAN_CHOOSE,
) = range(20, 25)  # start at 20 — no collision with other handlers


# ─────────────────────────────────────────
# Admin guard
# ─────────────────────────────────────────

def admin_only(func):
    """
    Decorator — silently ignores any call from
    a non-admin user. No error message exposed
    to the public.
    """
    async def wrapper(
        update: Update,
        context: ContextTypes.DEFAULT_TYPE
    ):
        if update.callback_query:
            user_id = update.callback_query.from_user.id
        else:
            user_id = update.effective_user.id

        if user_id not in ADMIN_IDS:
            logger.warning(
                f"Admin access denied: user {user_id} "
                f"tried {func.__name__}"
            )
            return ConversationHandler.END
        return await func(update, context)
    return wrapper


# ─────────────────────────────────────────
# /admin — main panel
# ─────────────────────────────────────────

@admin_only
async def admin_panel(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Main admin panel — shows 4 action buttons."""
    await update.message.reply_text(
        "🛠 <b>Admin Panel</b>\n\n"
        "What would you like to do?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "📣 Broadcast to All Users",
                callback_data="admin_broadcast_all"
            )],
            [InlineKeyboardButton(
                "🎯 Broadcast to Specific Users",
                callback_data="admin_broadcast_target"
            )],
            [InlineKeyboardButton(
                "⚙️ Upgrade / Downgrade User Plan",
                callback_data="admin_plan"
            )],
            [InlineKeyboardButton(
                "📊 Bot Stats",
                callback_data="admin_stats"
            )]
        ])
    )


# ─────────────────────────────────────────
# 1. Broadcast to all users
# ─────────────────────────────────────────

@admin_only
async def broadcast_all_entry(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    # Get total user count for awareness
    total = _get_total_users()
    await query.message.reply_text(
        f"📣 <b>Broadcast to All Users</b>\n\n"
        f"This will send your message to "
        f"<b>{total} users</b>.\n\n"
        f"Send the message now.\n"
        f"Supports HTML formatting.\n\n"
        f"Or /cancel to go back.",
        parse_mode="HTML"
    )
    return BROADCAST_ALL_MSG


@admin_only
async def received_broadcast_all_msg(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    message  = update.message.text.strip()
    user_ids = _get_all_user_ids()

    await update.message.reply_text(
        f"📤 Sending to {len(user_ids)} users..."
    )

    sent, failed = await _blast(
        context.bot, user_ids, message
    )

    await update.message.reply_text(
        f"✅ <b>Broadcast complete.</b>\n\n"
        f"📨 Sent: <b>{sent}</b>\n"
        f"❌ Failed: <b>{failed}</b>\n"
        f"<i>(Failed = user blocked bot)</i>",
        parse_mode="HTML"
    )
    return ConversationHandler.END


# ─────────────────────────────────────────
# 2. Broadcast to specific users
# ─────────────────────────────────────────

@admin_only
async def broadcast_target_entry(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    await query.message.reply_text(
        "🎯 <b>Broadcast to Specific Users</b>\n\n"
        "Send the Telegram IDs to message.\n"
        "Separate multiple IDs with commas:\n\n"
        "<code>123456789, 987654321</code>\n\n"
        "Or /cancel to go back.",
        parse_mode="HTML"
    )
    return BROADCAST_TARGET_IDS


@admin_only
async def received_broadcast_target_ids(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    raw     = update.message.text.strip()
    ids     = _parse_ids(raw)

    if not ids:
        await update.message.reply_text(
            "⚠️ No valid IDs found.\n"
            "Send numeric Telegram IDs separated by commas."
        )
        return BROADCAST_TARGET_IDS

    context.user_data["target_ids"] = ids
    await update.message.reply_text(
        f"✅ Targeting <b>{len(ids)}</b> user(s).\n\n"
        f"Now send the message to deliver.\n"
        f"Supports HTML formatting.\n\n"
        f"Or /cancel to go back.",
        parse_mode="HTML"
    )
    return BROADCAST_TARGET_MSG


@admin_only
async def received_broadcast_target_msg(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    message  = update.message.text.strip()
    user_ids = context.user_data.get("target_ids", [])

    if not user_ids:
        await update.message.reply_text(
            "Something went wrong. Use /admin to try again."
        )
        return ConversationHandler.END

    await update.message.reply_text(
        f"📤 Sending to {len(user_ids)} user(s)..."
    )

    sent, failed = await _blast(
        context.bot, user_ids, message
    )

    await update.message.reply_text(
        f"✅ <b>Broadcast complete.</b>\n\n"
        f"📨 Sent: <b>{sent}</b>\n"
        f"❌ Failed: <b>{failed}</b>",
        parse_mode="HTML"
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# 3. Upgrade / downgrade plan
# ─────────────────────────────────────────

@admin_only
async def plan_entry(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    await query.message.reply_text(
        "⚙️ <b>Upgrade / Downgrade User Plan</b>\n\n"
        "Send the Telegram ID(s) to modify.\n"
        "Separate multiple with commas:\n\n"
        "<code>123456789, 987654321</code>\n\n"
        "Or /cancel to go back.",
        parse_mode="HTML"
    )
    return PLAN_TARGET_IDS


@admin_only
async def received_plan_ids(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    raw = update.message.text.strip()
    ids = _parse_ids(raw)

    if not ids:
        await update.message.reply_text(
            "⚠️ No valid IDs found.\n"
            "Send numeric Telegram IDs separated by commas."
        )
        return PLAN_TARGET_IDS

    context.user_data["plan_target_ids"] = ids

    # Show current plan for each user
    lines = [
        f"👤 <b>Targeting {len(ids)} user(s):</b>\n"
    ]
    for uid in ids:
        user = get_user(uid)
        plan = user["plan"] if user else "not found"
        lines.append(f"• <code>{uid}</code> → current: <b>{plan}</b>")

    lines.append("\nChoose the new plan:")

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "⭐ Pro",         callback_data="setplan_pro"
                ),
                InlineKeyboardButton(
                    "🆓 Free",        callback_data="setplan_free"
                ),
            ],
            [
                InlineKeyboardButton(
                    "🎁 Trial",       callback_data="setplan_trial"
                ),
                InlineKeyboardButton(
                    "🚫 Banned",      callback_data="setplan_banned"
                ),
            ]
        ])
    )
    return PLAN_CHOOSE


@admin_only
async def received_plan_choice(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    plan     = query.data.replace("setplan_", "")
    user_ids = context.user_data.get("plan_target_ids", [])
    await query.answer()

    if not user_ids:
        await query.message.reply_text(
            "Something went wrong. Use /admin to try again."
        )
        return ConversationHandler.END

    results = []
    for uid in user_ids:
        try:
            # Ensure user exists in DB before updating
            get_or_create_user(uid)

            if plan == "free":
                downgrade_user(uid)
            else:
                upgrade_user(uid, plan)

            # Notify the user of their plan change
            plan_messages = {
                "pro":    "🎉 Your plan has been upgraded to <b>Pro</b>!",
                "trial":  "🎁 Your <b>Pro trial</b> has been activated!",
                "free":   "ℹ️ Your plan has been changed to <b>Free</b>.",
                "banned": "🚫 Your account has been suspended."
            }
            msg = plan_messages.get(plan)
            if msg:
                try:
                    await context.bot.send_message(
                        chat_id    = uid,
                        text       = msg,
                        parse_mode = "HTML"
                    )
                except Exception:
                    pass  # User may have blocked bot

            results.append(f"✅ <code>{uid}</code> → <b>{plan}</b>")

        except Exception as e:
            results.append(f"❌ <code>{uid}</code> → failed: {e}")
            logger.error(f"Admin plan change failed for {uid}: {e}")

    await query.message.reply_text(
        f"⚙️ <b>Plan update complete.</b>\n\n"
        + "\n".join(results),
        parse_mode="HTML"
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# 4. Bot stats
# ─────────────────────────────────────────

@admin_only
async def bot_stats(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    stats = _get_stats()

    await query.message.reply_text(
        f"📊 <b>JobRadar Bot Stats</b>\n\n"

        f"─────────────────────────\n"
        f"👥 <b>Users</b>\n"
        f"─────────────────────────\n"
        f"Total users:        <b>{stats['total_users']}</b>\n"
        f"Active users:       <b>{stats['active_users']}</b>\n"
        f"New today:          <b>{stats['new_today']}</b>\n"
        f"New this week:      <b>{stats['new_week']}</b>\n\n"

        f"─────────────────────────\n"
        f"📦 <b>Plans</b>\n"
        f"─────────────────────────\n"
        f"Pro users:          <b>{stats['pro_users']}</b>\n"
        f"Trial users:        <b>{stats['trial_users']}</b>\n"
        f"Free users:         <b>{stats['free_users']}</b>\n"
        f"Banned users:       <b>{stats['banned_users']}</b>\n\n"

        f"─────────────────────────\n"
        f"🔔 <b>Alerts</b>\n"
        f"─────────────────────────\n"
        f"Total alerts:       <b>{stats['total_alerts']}</b>\n"
        f"Active alerts:      <b>{stats['active_alerts']}</b>\n"
        f"Alerts per user:    <b>{stats['alerts_per_user']}</b>\n\n"

        f"─────────────────────────\n"
        f"💼 <b>Jobs & Matches</b>\n"
        f"─────────────────────────\n"
        f"Total jobs in DB:   <b>{stats['total_jobs']}</b>\n"
        f"Jobs today:         <b>{stats['jobs_today']}</b>\n"
        f"Total matches:      <b>{stats['total_matches']}</b>\n"
        f"Matches today:      <b>{stats['matches_today']}</b>\n"
        f"Matches this week:  <b>{stats['matches_week']}</b>\n\n"

        f"─────────────────────────\n"
        f"📌 <b>Top Sources Today</b>\n"
        f"─────────────────────────\n"
        f"{stats['top_sources']}",

        parse_mode="HTML"
    )


# ─────────────────────────────────────────
# DB helpers
# ─────────────────────────────────────────

def _get_all_user_ids() -> list[int]:
    conn = get_conn()
    c    = conn.cursor()
    c.execute("SELECT user_id FROM users")
    rows = c.fetchall()
    conn.close()
    return [r["user_id"] for r in rows]


def _get_total_users() -> int:
    conn = get_conn()
    c    = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users")
    count = c.fetchone()[0]
    conn.close()
    return count


def _get_stats() -> dict:
    conn = get_conn()
    c    = conn.cursor()

    def q(sql, params=()):
        c.execute(sql, params)
        return c.fetchone()[0]

    def qrows(sql, params=()):
        c.execute(sql, params)
        return c.fetchall()

    stats = {
        # Users
        "total_users":   q("SELECT COUNT(*) FROM users"),
        "active_users":  q(
            """SELECT COUNT(DISTINCT user_id) FROM alerts
               WHERE active = 1"""
        ),
        "new_today": q(
            """SELECT COUNT(*) FROM users
               WHERE activated_at >= datetime('now', '-1 day')"""
        ),
        "new_week": q(
            """SELECT COUNT(*) FROM users
               WHERE activated_at >= datetime('now', '-7 days')"""
        ),

        # Plans
        "pro_users":     q("SELECT COUNT(*) FROM users WHERE plan = 'pro'"),
        "trial_users":   q("SELECT COUNT(*) FROM users WHERE plan = 'trial'"),
        "free_users":    q("SELECT COUNT(*) FROM users WHERE plan = 'free'"),
        "banned_users":  q("SELECT COUNT(*) FROM users WHERE plan = 'banned'"),

        # Alerts
        "total_alerts":  q("SELECT COUNT(*) FROM alerts"),
        "active_alerts": q("SELECT COUNT(*) FROM alerts WHERE active = 1"),

        # Jobs
        "total_jobs":    q("SELECT COUNT(*) FROM jobs"),
        "jobs_today":    q(
            """SELECT COUNT(*) FROM jobs
               WHERE fetched_at >= datetime('now', '-1 day')"""
        ),

        # Matches
        "total_matches":  q("SELECT COUNT(*) FROM matches"),
        "matches_today":  q(
            """SELECT COUNT(*) FROM matches
               WHERE delivered_at >= datetime('now', '-1 day')"""
        ),
        "matches_week":   q(
            """SELECT COUNT(*) FROM matches
               WHERE delivered_at >= datetime('now', '-7 days')"""
        ),
    }

    # Alerts per user
    total_u = stats["total_users"]
    total_a = stats["active_alerts"]
    stats["alerts_per_user"] = (
        round(total_a / total_u, 1) if total_u > 0 else 0
    )

    # Top sources today
    rows = qrows(
        """SELECT source, COUNT(*) as cnt
           FROM jobs
           WHERE fetched_at >= datetime('now', '-1 day')
           GROUP BY source
           ORDER BY cnt DESC
           LIMIT 6"""
    )
    source_labels = {
        "remoteok":       "RemoteOK",
        "weworkremotely": "We Work Remotely",
        "hackernews":     "Hacker News",
        "arbeitnow":      "Arbeitnow",
        "remotehub":      "RemoteHub",
        "jobicy":         "Jobicy",
    }
    if rows:
        lines = [
            f"• {source_labels.get(r['source'], r['source'])}: "
            f"<b>{r['cnt']}</b>"
            for r in rows
        ]
        stats["top_sources"] = "\n".join(lines)
    else:
        stats["top_sources"] = "<i>No data yet</i>"

    conn.close()
    return stats


# ─────────────────────────────────────────
# Broadcast helper
# ─────────────────────────────────────────

async def _blast(
    bot, user_ids: list[int], message: str
) -> tuple[int, int]:
    """
    Send a message to a list of user IDs.
    Batches at 25/second to respect Telegram rate limits.
    Returns (sent_count, failed_count).
    """
    import asyncio
    sent   = 0
    failed = 0

    for i in range(0, len(user_ids), 25):
        batch = user_ids[i:i + 25]
        for uid in batch:
            try:
                await bot.send_message(
                    chat_id    = uid,
                    text       = message,
                    parse_mode = "HTML"
                )
                sent += 1
            except Exception as e:
                logger.warning(f"Broadcast failed for {uid}: {e}")
                failed += 1

        if i + 25 < len(user_ids):
            await asyncio.sleep(1)

    return sent, failed


# ─────────────────────────────────────────
# ID parser
# ─────────────────────────────────────────

def _parse_ids(raw: str) -> list[int]:
    """
    Parse a comma or newline separated string
    of Telegram user IDs into a list of integers.
    Silently skips anything that isn't a valid integer.
    """
    parts = raw.replace("\n", ",").split(",")
    ids   = []
    for p in parts:
        p = p.strip()
        try:
            ids.append(int(p))
        except ValueError:
            continue
    return ids


# ─────────────────────────────────────────
# Conversation handler
# ─────────────────────────────────────────

admin_conversation = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(
            broadcast_all_entry,     pattern="^admin_broadcast_all$"
        ),
        CallbackQueryHandler(
            broadcast_target_entry,  pattern="^admin_broadcast_target$"
        ),
        CallbackQueryHandler(
            plan_entry,              pattern="^admin_plan$"
        ),
        CallbackQueryHandler(
            bot_stats,               pattern="^admin_stats$"
        ),
    ],
    states={
        BROADCAST_ALL_MSG: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_broadcast_all_msg
            )
        ],
        BROADCAST_TARGET_IDS: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_broadcast_target_ids
            )
        ],
        BROADCAST_TARGET_MSG: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_broadcast_target_msg
            )
        ],
        PLAN_TARGET_IDS: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_plan_ids
            )
        ],
        PLAN_CHOOSE: [
            CallbackQueryHandler(
                received_plan_choice, pattern="^setplan_"
            )
        ],
    },
    fallbacks=[
        CommandHandler("cancel", lambda u, c: (
            u.message.reply_text("❌ Cancelled.") or
            ConversationHandler.END
        ))
    ]
)
