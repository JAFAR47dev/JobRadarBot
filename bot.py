### `bot.py`
import logging
import datetime
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    PreCheckoutQueryHandler,
    MessageHandler,
    filters
)

from config import BOT_TOKEN
from db.database import init_db
from services.scheduler import (
    register_jobs,
    fetch_match_deliver
)
from services.checker import create_shared_session

# Handlers
from handlers.start import (
    start,
    how_it_works_callback,
    view_matches_callback,
    browse_jobs_callback,
    my_alerts_callback,
    quick_upgrade_callback
)
from handlers.alerts import (
    new_alert_conversation,
    list_alerts,
    delete_alert_callback,
    confirm_delete_alert,
    cancel_delete_alert,
    edit_alert_callback,
    cancel_edit_callback,
    mark_seen_callback
)
from handlers.payments import (
    upgrade,
    pay_monthly_callback,
    pay_yearly_callback,
    precheckout,
    payment_success
)
from handlers.help import help_command
from handlers.filters import edit_alert_conversation
# ─────────────────────────────────────────
# Logging
# ─────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s — %(name)s — %(levelname)s — %(message)s"
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logging.getLogger("aiohttp").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Lifecycle hooks
# ─────────────────────────────────────────

async def post_init(app):
    """
    Runs after bot initialises — before polling starts.

    1. Create shared aiohttp session
    2. Register all scheduled jobs
    3. Run one immediate fetch cycle so users
       see fresh jobs from first startup
    """
    logger.info("Bot: initialising")

    # Shared HTTP session for all source fetchers
    from services.checker import create_shared_session
    app.bot_data["aiohttp_session"] = await create_shared_session()
    logger.info("Bot: shared aiohttp session created")

    # Register all JobQueue scheduled tasks
    register_jobs(app)
    logger.info("Bot: scheduled jobs registered")

    logger.info("Bot: initialisation complete")


async def post_shutdown(app):
    """
    Runs on shutdown — close shared HTTP session cleanly.
    Prevents unclosed connector warnings on Render restarts.
    """
    session = app.bot_data.get("aiohttp_session")
    if session and not session.closed:
        await session.close()
        logger.info("Bot: aiohttp session closed")


# ─────────────────────────────────────────
# Main
# ─────────────────────────────────────────

def main():
    # Initialise database and run migrations
    init_db()
    logger.info("Bot: database initialised")

    # Build application
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_stop(post_shutdown)
        .build()
    )

    # ── Core commands ──────────────────────────────────────────
    app.add_handler(CommandHandler("start",     start))
    app.add_handler(CommandHandler("newalert",  new_alert_conversation))
    app.add_handler(CommandHandler("myalerts",  list_alerts))
    app.add_handler(CommandHandler("upgrade",   upgrade))
    app.add_handler(CommandHandler("help",      help_command))

    # ── Conversations ──────────────────────────────────────────
    # Must be registered before generic CallbackQueryHandlers
    app.add_handler(new_alert_conversation)
    app.add_handler(edit_alert_conversation)


    # ── Start screen callbacks ─────────────────────────────────
    app.add_handler(CallbackQueryHandler(
        how_it_works_callback,  pattern="^how_it_works$"
    ))
    app.add_handler(CallbackQueryHandler(
        view_matches_callback,  pattern="^view_matches$"
    ))
    app.add_handler(CallbackQueryHandler(
        browse_jobs_callback,   pattern="^browse_jobs$"
    ))
    app.add_handler(CallbackQueryHandler(
        my_alerts_callback,     pattern="^my_alerts$"
    ))
    app.add_handler(CallbackQueryHandler(
        quick_upgrade_callback, pattern="^quick_upgrade$"
    ))

    # ── Alert management callbacks ─────────────────────────────
    app.add_handler(CallbackQueryHandler(
        list_alerts,            pattern="^my_alerts$"
    ))
    app.add_handler(CallbackQueryHandler(
        delete_alert_callback,  pattern="^delalert_"
    ))
    app.add_handler(CallbackQueryHandler(
        confirm_delete_alert,   pattern="^confirmdelalert_"
    ))
    app.add_handler(CallbackQueryHandler(
        cancel_delete_alert,    pattern="^canceldelalert_"
    ))
    app.add_handler(CallbackQueryHandler(
        edit_alert_callback,    pattern="^editalert_"
    ))
    app.add_handler(CallbackQueryHandler(
        cancel_edit_callback,   pattern="^cancel_edit$"
    ))
    app.add_handler(CallbackQueryHandler(
        mark_seen_callback,     pattern="^seen_"
    ))

    # ── Payment callbacks ──────────────────────────────────────
    app.add_handler(CallbackQueryHandler(
        upgrade,                pattern="^upgrade$"
    ))
    app.add_handler(CallbackQueryHandler(
        pay_monthly_callback,   pattern="^pay_monthly$"
    ))
    app.add_handler(CallbackQueryHandler(
        pay_yearly_callback,    pattern="^pay_yearly$"
    ))

    # ── Help callback ──────────────────────────────────────────
    app.add_handler(CallbackQueryHandler(
        help_command,           pattern="^help$"
    ))

    # ── Payments ───────────────────────────────────────────────
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(
        filters.SUCCESSFUL_PAYMENT, payment_success
    ))

    # ─────────────────────────────────────
    # Start polling
    # ─────────────────────────────────────
    logger.info("Bot: starting polling")
    app.run_polling(
        allowed_updates=[
            "message",
            "callback_query",
            "pre_checkout_query",
            "shipping_query"
        ]
    )


if __name__ == "__main__":
    main()





start - Home screen and quick actions
newalert - Create a new job alert
myalerts - View and manage your alerts
upgrade - Upgrade to Pro
help - Commands, tips, and plan info
