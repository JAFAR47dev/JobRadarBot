import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from db.database import is_pro, get_user
from config import (
    FREE_ALERT_LIMIT,
    PRO_MONTHLY_PRICE,
    PRO_YEARLY_PRICE,
    PRO_YEARLY_SAVING
)

logger = logging.getLogger(__name__)


async def help_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Works from both /help command and callback query.
    Content adapts to free vs Pro plan.
    """
    if update.callback_query:
        user_id  = update.callback_query.from_user.id
        reply_fn = update.callback_query.message.reply_text
        await update.callback_query.answer()
    else:
        user_id  = update.effective_user.id
        reply_fn = update.message.reply_text

    pro  = is_pro(user_id)
    user = get_user(user_id)

    plan_label = (
        "✅ Pro (Trial)" if user and user["plan"] == "trial" else
        "✅ Pro"         if pro                               else
        "🆓 Free"
    )

    await reply_fn(
        _build_help_text(pro, plan_label),
        parse_mode="HTML",
        reply_markup=_build_help_keyboard(pro)
    )


# ─────────────────────────────────────────
# Help text builder
# ─────────────────────────────────────────

def _build_help_text(pro: bool, plan_label: str) -> str:
    return (
        f"📖 <b>JobRadar Help</b>\n"
        f"Your plan: <b>{plan_label}</b>\n\n"

        f"─────────────────────────\n"
        f"⚙️ <b>Commands</b>\n"
        f"─────────────────────────\n\n"

        f"/start — Home screen\n"
        f"<i>See your alerts, unread matches, "
        f"and quick actions</i>\n\n"

        f"/newalert — Create a new job alert\n"
        f"<i>Set keywords, filters, and delivery "
        f"preferences</i>\n\n"

        f"/myalerts — Manage your alerts\n"
        f"<i>View stats, edit filters, delete alerts</i>\n\n"

        f"/upgrade — Upgrade to Pro\n"
        f"<i>Monthly or yearly plan via Telegram Stars</i>\n\n"

        f"/help — This message\n\n"

        f"─────────────────────────\n"
        f"📦 <b>Free Plan</b>\n"
        f"─────────────────────────\n\n"

        f"• {FREE_ALERT_LIMIT} active alerts\n"
        f"• Daily digest at 8AM\n"
        f"• Keyword + remote filter\n"
        f"• All 6 job sources included\n\n"

        f"─────────────────────────\n"
        f"⭐ <b>Pro Plan</b>\n"
        f"─────────────────────────\n\n"

        f"• Unlimited alerts\n"
        f"• ⚡ Instant delivery — not daily\n"
        f"• 🔍 Exclude keywords filter\n"
        f"• 💰 Salary minimum filter\n"
        f"• 👁 Seen tracking — no repeated jobs\n"
        f"• 📊 Weekly match summary\n\n"

        f"💰 <b>Monthly:</b> {PRO_MONTHLY_PRICE} Stars/month\n"
        f"💰 <b>Yearly:</b>  {PRO_YEARLY_PRICE} Stars/year "
        f"<i>(save {PRO_YEARLY_SAVING} Stars)</i>\n\n"

        f"─────────────────────────\n"
        f"🔔 <b>How alerts work</b>\n"
        f"─────────────────────────\n\n"

        f"1️⃣ You set keywords — e.g. "
        f"<code>Python, Django</code>\n"
        f"2️⃣ We scan 6 boards every 15 minutes\n"
        f"3️⃣ Any job matching your keywords is caught\n"
        f"4️⃣ You get it here — instantly (Pro) "
        f"or daily (Free)\n\n"

        f"─────────────────────────\n"
        f"💡 <b>Tips</b>\n"
        f"─────────────────────────\n\n"

        f"• <b>Multiple keywords</b> — separate with commas.\n"
        f"  <code>React, Vue, Angular</code> catches any frontend role.\n\n"

        f"• <b>Be specific first</b> — start narrow "
        f"(<code>FastAPI developer</code>),\n"
        f"  broaden if matches are too few "
        f"(<code>Python developer</code>).\n\n"

        f"• <b>Exclude noise</b> — use exclude keywords "
        f"to filter out\n"
        f"  seniority levels or tech you don't want.\n"
        f"  e.g. exclude <code>senior, lead, Java</code>.\n\n"

        f"• <b>Multiple alerts</b> — create one alert per "
        f"role type\n"
        f"  to get clean, labelled notifications.\n"
        f"  e.g. 'Backend Jobs', 'ML Jobs', 'DevOps Jobs'.\n\n"

        f"─────────────────────────\n"
        f"📌 <b>Job sources</b>\n"
        f"─────────────────────────\n\n"

        f"• RemoteOK\n"
        f"• We Work Remotely\n"
        f"• Hacker News — Who's Hiring\n"
        f"• Arbeitnow\n"
        f"• RemoteHub\n"
        f"• Jobicy\n\n"

        f"<i>New sources added regularly.</i>"
    )


# ─────────────────────────────────────────
# Keyboard builder
# ─────────────────────────────────────────

def _build_help_keyboard(pro: bool) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(
            "🔍 Create Alert",
            callback_data="new_alert"
        )],
        [InlineKeyboardButton(
            "📋 My Alerts",
            callback_data="my_alerts"
        )],
    ]

    if not pro:
        buttons.append([
            InlineKeyboardButton(
                f"⭐ Upgrade to Pro",
                callback_data="upgrade"
            )
        ])

    return InlineKeyboardMarkup(buttons)
