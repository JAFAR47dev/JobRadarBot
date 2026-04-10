### `services/scheduler.py`
import asyncio
import logging
import datetime
from telegram.ext import ContextTypes

from services.fetcher  import JobFetcher
from services.matcher  import JobMatcher
from notifications.delivery import deliver_matches

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Fetch → Match → Deliver pipeline
# ─────────────────────────────────────────

async def fetch_match_deliver(context: ContextTypes.DEFAULT_TYPE):
    """
    Core pipeline job — runs on a schedule via JobQueue.

    Steps:
    1. Fetch new jobs from all sources
    2. If new jobs exist → run matcher
    3. If matches exist → deliver to users

    Pro users receive instant delivery here.
    Free users have matches queued for daily digest.
    """
    try:
        session = context.bot_data.get("aiohttp_session")
        fetcher = JobFetcher(session=session)

        # ── Step 1: Fetch ──────────────────
        logger.info("Pipeline: starting fetch")
        fetch_result = await fetcher.run()

        if not fetch_result.has_new_jobs:
            logger.info("Pipeline: no new jobs — skipping match")
            return

        logger.info(
            f"Pipeline: {fetch_result.total_new} new jobs — "
            f"starting match"
        )

        # ── Step 2: Match ──────────────────
        matcher      = JobMatcher()
        match_result = await matcher.run(fetch_result.new_job_ids)

        if not match_result.has_matches:
            logger.info("Pipeline: no matches — skipping delivery")
            return

        logger.info(
            f"Pipeline: {match_result.total_matches} matches — "
            f"starting delivery"
        )

        # ── Step 3: Deliver ────────────────
        await deliver_matches(context.bot, match_result)

    except Exception as e:
        logger.error(
            f"Pipeline: unhandled error: {e}",
            exc_info=True
        )


# ─────────────────────────────────────────
# Daily digest
# ─────────────────────────────────────────

async def send_daily_digest(context: ContextTypes.DEFAULT_TYPE):
    """
    Runs once per day for free users.
    Batches all undelivered matches from the past 24 hours
    into a single digest message per alert.
    """
    try:
        from db.database import get_all_active_users, get_alerts
        from notifications.delivery import deliver_digest

        users = await asyncio.get_event_loop().run_in_executor(
            None, get_all_active_users
        )

        if not users:
            return

        digest_count = 0
        for user in users:
            user_id = user["user_id"]
            from db.database import is_pro
            pro     = await asyncio.get_event_loop().run_in_executor(
                None, lambda: is_pro(user_id)
            )

            # Pro users get instant delivery — skip digest
            if pro:
                continue

            alerts = await asyncio.get_event_loop().run_in_executor(
                None, lambda: get_alerts(user_id)
            )

            for alert in alerts:
                try:
                    sent = await deliver_digest(
                        context.bot, alert, user_id
                    )
                    if sent:
                        digest_count += 1
                except Exception as e:
                    logger.warning(
                        f"Digest: failed for user {user_id} "
                        f"alert {alert['id']}: {e}"
                    )
                    continue

        logger.info(f"Digest: sent {digest_count} digest messages")

    except Exception as e:
        logger.error(
            f"Digest: unhandled error: {e}",
            exc_info=True
        )


# ─────────────────────────────────────────
# Trial expiry
# ─────────────────────────────────────────

async def check_expired_trials(context: ContextTypes.DEFAULT_TYPE):
    """
    Runs daily. Finds expired trial users, downgrades
    them, and sends a conversion message.
    """
    try:
        from db.database import get_expired_trials, downgrade_user
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        expired = await asyncio.get_event_loop().run_in_executor(
            None, get_expired_trials
        )

        if not expired:
            return

        for user in expired:
            user_id = user["user_id"]
            try:
                await asyncio.get_event_loop().run_in_executor(
                    None, lambda: downgrade_user(user_id)
                )

                await context.bot.send_message(
                    chat_id=user_id,
                    text=(
                        "⏰ <b>Your 7-day Pro trial has ended.</b>\n\n"
                        "Your alerts are still active but job matches "
                        "are now delivered once daily instead of "
                        "instantly.\n\n"
                        "Upgrade to Pro to get:\n"
                        "⚡ Instant delivery the moment a job posts\n"
                        "🔍 Exclude keywords filter\n"
                        "💰 Salary minimum filter\n"
                        "👁 Seen job tracking — never see the same "
                        "job twice\n"
                        "➕ Unlimited alerts\n\n"
                        "👇 <b>Lock in Pro — 500 Stars/month.</b>"
                    ),
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton(
                            "⭐ Upgrade to Pro",
                            callback_data="upgrade"
                        )
                    ]])
                )
                logger.info(f"Trial expired: user {user_id} downgraded")

            except Exception as e:
                logger.warning(
                    f"Trial expiry: failed for {user_id}: {e}"
                )
                continue

    except Exception as e:
        logger.error(
            f"Trial expiry: unhandled error: {e}",
            exc_info=True
        )


# ─────────────────────────────────────────
# Weekly digest
# ─────────────────────────────────────────

async def send_weekly_summary(context: ContextTypes.DEFAULT_TYPE):
    """
    Runs every Monday at 9AM.
    Sends each active user a summary of their alerts
    and match counts from the past week.
    """
    try:
        from db.database import (
            get_all_active_users, get_alerts,
            get_weekly_match_count, is_pro
        )
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        users = await asyncio.get_event_loop().run_in_executor(
            None, get_all_active_users
        )

        for user in users:
            user_id = user["user_id"]
            try:
                alerts = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: get_alerts(user_id)
                )
                if not alerts:
                    continue

                pro = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: is_pro(user_id)
                )

                lines = ["📊 <b>Your Weekly Job Alert Summary</b>\n"]
                total_week = 0

                for alert in alerts:
                    count      = await asyncio.get_event_loop().run_in_executor(
                        None, lambda: get_weekly_match_count(alert["id"])
                    )
                    total_week += count
                    label      = alert["label"] or alert["keywords"]
                    keywords   = alert["keywords"]

                    if pro:
                        lines.append(
                            f"🔔 <b>{label}</b>\n"
                            f"   🔑 Keywords: {keywords}\n"
                            f"   📬 Matches this week: <b>{count}</b>\n"
                        )
                    else:
                        # Tease Pro features to free users
                        lines.append(
                            f"🔔 <b>{label}</b>\n"
                            f"   🔑 Keywords: {keywords}\n"
                            f"   📬 Matches this week: <b>{count}</b>\n"
                            f"   ⚡ Instant delivery: "
                            f"<i>Pro only</i>\n"
                        )

                lines.append(
                    f"\n📈 Total matches this week: <b>{total_week}</b>"
                )

                if not pro:
                    lines.append(
                        "\n🔒 Upgrade to Pro for instant delivery, "
                        "salary filters, and seen-job tracking."
                    )

                keyboard = None if pro else InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        "⭐ Upgrade to Pro",
                        callback_data="upgrade"
                    )
                ]])

                await context.bot.send_message(
                    chat_id=user_id,
                    text="\n".join(lines),
                    parse_mode="HTML",
                    reply_markup=keyboard
                )

            except Exception as e:
                logger.warning(
                    f"Weekly summary: failed for {user_id}: {e}"
                )
                continue

    except Exception as e:
        logger.error(
            f"Weekly summary: unhandled error: {e}",
            exc_info=True
        )


# ─────────────────────────────────────────
# Registration
# ─────────────────────────────────────────

def register_jobs(app):
    """
    Register all scheduled jobs with the PTB JobQueue.
    Called once from bot.py post_init.
    """

    # ── Main pipeline ──────────────────────────────────────────
    # Fetch → match → deliver every 15 minutes
    # If any Pro users exist this should be reduced to 5 minutes
    # That logic can be added later as user base grows
    app.job_queue.run_repeating(
        fetch_match_deliver,
        interval=15 * 60,   # 15 minutes
        first=30,           # first run 30 seconds after startup
        name="fetch_match_deliver"
    )

    # ── Daily digest for free users ────────────────────────────
    app.job_queue.run_daily(
        send_daily_digest,
        time=datetime.time(hour=8, minute=0),
        name="daily_digest"
    )

    # ── Trial expiry check ─────────────────────────────────────
    app.job_queue.run_daily(
        check_expired_trials,
        time=datetime.time(hour=9, minute=0),
        name="trial_expiry_check"
    )

    # ── Weekly summary — Mondays at 9AM ────────────────────────
    app.job_queue.run_daily(
        send_weekly_summary,
        time=datetime.time(hour=9, minute=0),
        days=(1,),          # 1 = Monday
        name="weekly_summary"
    )

    logger.info("Scheduler: all jobs registered")
