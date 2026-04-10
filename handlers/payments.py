### `handlers/payments.py`

```python
import logging
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    LabeledPrice
)
from telegram.ext import ContextTypes
from db.database import upgrade_user, get_user
from config import (
    PRO_MONTHLY_PRICE,
    PRO_YEARLY_PRICE,
    PRO_YEARLY_SAVING
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# /upgrade entry point
# ─────────────────────────────────────────

async def upgrade(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Works from both /upgrade command and callback query.
    Shows both monthly and yearly plans side by side.
    Yearly plan is framed as the better deal.
    """
    if update.callback_query:
        user_id  = update.callback_query.from_user.id
        reply_fn = update.callback_query.message.reply_text
        await update.callback_query.answer()
    else:
        user_id  = update.effective_user.id
        reply_fn = update.message.reply_text

    user = get_user(user_id)
    on_trial = user and user["plan"] == "trial"

    trial_line = (
        "⏰ <b>Your free trial is ending soon.</b>\n"
        "Lock in Pro before your instant delivery stops.\n\n"
    ) if on_trial else ""

    await reply_fn(
        f"{trial_line}"
        f"⭐ <b>Upgrade to JobRadar Pro</b>\n\n"

        f"<b>What you unlock:</b>\n"
        f"⚡ Instant delivery — not daily\n"
        f"🔍 Exclude keywords filter\n"
        f"💰 Salary minimum filter\n"
        f"👁 Seen tracking — no repeated jobs\n"
        f"➕ Unlimited alerts\n"
        f"📊 Weekly match summary\n\n"

        f"─────────────────────────\n"
        f"📅 <b>Monthly</b>\n"
        f"   {PRO_MONTHLY_PRICE} Stars / month\n\n"

        f"📆 <b>Yearly</b>  🏷 <i>Save {PRO_YEARLY_SAVING} Stars</i>\n"
        f"   {PRO_YEARLY_PRICE} Stars / year\n"
        f"   <i>(equivalent to "
        f"{PRO_YEARLY_PRICE // 12} Stars/month)</i>\n"
        f"─────────────────────────\n\n"

        f"👇 Choose your plan:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    f"📅 Monthly — {PRO_MONTHLY_PRICE} ⭐",
                    callback_data="pay_monthly"
                )
            ],
            [
                InlineKeyboardButton(
                    f"📆 Yearly — {PRO_YEARLY_PRICE} ⭐  🏆 Best Value",
                    callback_data="pay_yearly"
                )
            ]
        ])
    )


# ─────────────────────────────────────────
# Payment invoice triggers
# ─────────────────────────────────────────

async def pay_monthly_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Send Telegram Stars invoice for monthly plan."""
    query = update.callback_query
    await query.answer()
    await _send_invoice(
        context=context,
        chat_id=query.from_user.id,
        plan="monthly",
        title="JobRadar Pro — Monthly",
        description=(
            "Instant job delivery · Unlimited alerts · "
            "Salary & exclude filters · Seen tracking"
        ),
        payload="pro_monthly",
        price=PRO_MONTHLY_PRICE
    )


async def pay_yearly_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Send Telegram Stars invoice for yearly plan."""
    query = update.callback_query
    await query.answer()
    await _send_invoice(
        context=context,
        chat_id=query.from_user.id,
        plan="yearly",
        title="JobRadar Pro — Yearly",
        description=(
            f"Best value — save {PRO_YEARLY_SAVING} Stars. "
            "Instant delivery · Unlimited alerts · "
            "Salary & exclude filters · Seen tracking"
        ),
        payload="pro_yearly",
        price=PRO_YEARLY_PRICE
    )


async def _send_invoice(
    context, chat_id: int,
    plan: str, title: str,
    description: str, payload: str,
    price: int
):
    """
    Send a Telegram Stars payment invoice.
    Currency is XTR for Stars payments.
    """
    try:
        await context.bot.send_invoice(
            chat_id     = chat_id,
            title       = title,
            description = description,
            payload     = payload,
            currency    = "XTR",
            prices      = [LabeledPrice(title, price)]
        )
    except Exception as e:
        logger.error(
            f"Invoice send failed for {chat_id} "
            f"plan={plan}: {e}",
            exc_info=True
        )
        await context.bot.send_message(
            chat_id    = chat_id,
            text       = (
                "⚠️ Something went wrong sending the invoice.\n\n"
                "Please try again or contact support."
            )
        )


# ─────────────────────────────────────────
# Pre-checkout
# ─────────────────────────────────────────

async def precheckout(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Telegram calls this before completing payment.
    Must respond within 10 seconds or payment is cancelled.
    Always approve — validation happens in payment_success.
    """
    await update.pre_checkout_query.answer(ok=True)


# ─────────────────────────────────────────
# Payment success
# ─────────────────────────────────────────

async def payment_success(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Fired after Telegram confirms Stars payment.
    Upgrades user in DB and sends confirmation.
    """
    user_id = update.effective_user.id
    payload = update.message.successful_payment.invoice_payload
    stars   = update.message.successful_payment.total_amount

    try:
        # Determine plan from payload
        if payload == "pro_monthly":
            plan       = "pro"
            plan_label = "Monthly"
            expiry     = _months_from_now(1)
        elif payload == "pro_yearly":
            plan       = "pro"
            plan_label = "Yearly"
            expiry     = _months_from_now(12)
        else:
            logger.warning(
                f"Unknown payment payload: {payload} "
                f"user={user_id}"
            )
            return

        # Upgrade in DB
        upgrade_user(user_id, plan)
        _set_pro_expiry(user_id, expiry)

        logger.info(
            f"Payment success: user={user_id} "
            f"plan={plan_label} stars={stars}"
        )

        # Confirmation message
        await update.message.reply_text(
            f"🎉 <b>Welcome to JobRadar Pro!</b>\n\n"
            f"📦 Plan: <b>{plan_label}</b>\n"
            f"📅 Renews: <b>{_format_expiry(expiry)}</b>\n\n"

            f"<b>What's active now:</b>\n"
            f"⚡ Instant delivery — no more waiting\n"
            f"🔍 Exclude keywords — alerts now filter noise\n"
            f"💰 Salary filter — active on all your alerts\n"
            f"👁 Seen tracking — no repeated jobs\n"
            f"➕ Unlimited alerts\n\n"

            f"I'm scanning 6 job boards every 15 minutes.\n"
            f"The next match is on its way. 🎯",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(
                    "📋 My Alerts",
                    callback_data="my_alerts"
                )],
                [InlineKeyboardButton(
                    "➕ Add New Alert",
                    callback_data="new_alert"
                )]
            ])
        )

    except Exception as e:
        logger.error(
            f"Payment success handler error "
            f"user={user_id}: {e}",
            exc_info=True
        )
        # Still confirm to user even if our DB update failed
        await update.message.reply_text(
            "✅ Payment received! Your Pro access is being "
            "activated. If anything looks wrong in a few "
            "minutes please contact support."
        )


# ─────────────────────────────────────────
# Pro expiry helpers
# ─────────────────────────────────────────

def _months_from_now(months: int) -> str:
    """Return ISO datetime string N months from now."""
    from datetime import datetime
    from dateutil.relativedelta import relativedelta
    return (
        datetime.now() + relativedelta(months=months)
    ).isoformat()


def _format_expiry(iso_str: str) -> str:
    """Format ISO expiry date for display."""
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%B %d, %Y")
    except Exception:
        return iso_str


def _set_pro_expiry(user_id: int, expiry: str):
    """
    Store pro_expires date in DB.
    Requires a pro_expires column in users table.
    Added via migration in init_db.
    """
    from db.database import get_conn
    conn = get_conn()
    c    = conn.cursor()
    c.execute(
        "UPDATE users SET pro_expires = ? WHERE user_id = ?",
        (expiry, user_id)
    )
    conn.commit()
    conn.close()
