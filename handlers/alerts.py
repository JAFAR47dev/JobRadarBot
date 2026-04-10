### `handlers/alerts.py
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ContextTypes, ConversationHandler, CommandHandler,
    MessageHandler, CallbackQueryHandler, filters
)
from db.database import (
    add_alert, get_alerts, get_alert, delete_alert,
    update_alert, count_alerts, get_match_stats,
    get_weekly_match_count, is_pro, alert_label_exists
)
from config import FREE_ALERT_LIMIT

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────
# Conversation states
# ─────────────────────────────────────────
(
    ASK_KEYWORDS,
    ASK_LABEL,
    ASK_REMOTE,
    ASK_JOB_TYPE,
    ASK_SALARY,
    ASK_EXCLUDES,
    CONFIRM_ALERT,
) = range(7)

# Rate limiting
import time
_alert_cooldowns: dict[int, float] = {}
ALERT_COOLDOWN_SECONDS = 10


def _is_rate_limited(user_id: int) -> tuple[bool, int]:
    now  = time.monotonic()
    last = _alert_cooldowns.get(user_id, 0)
    diff = now - last
    if diff < ALERT_COOLDOWN_SECONDS:
        return True, int(ALERT_COOLDOWN_SECONDS - diff)
    return False, 0


def _stamp_cooldown(user_id: int):
    _alert_cooldowns[user_id] = time.monotonic()


# ─────────────────────────────────────────
# /newalert — conversation entry
# ─────────────────────────────────────────

async def new_alert_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Entry point — works from command and callback."""
    if update.callback_query:
        user_id  = update.callback_query.from_user.id
        reply_fn = update.callback_query.message.reply_text
        await update.callback_query.answer()
    else:
        user_id  = update.effective_user.id
        reply_fn = update.message.reply_text

    # Rate limit
    limited, remaining = _is_rate_limited(user_id)
    if limited:
        await reply_fn(
            f"⏳ Please wait <b>{remaining}s</b> "
            f"before creating another alert.",
            parse_mode="HTML"
        )
        return ConversationHandler.END

    # Plan limit check
    count = count_alerts(user_id)
    pro   = is_pro(user_id)
    if not pro and count >= FREE_ALERT_LIMIT:
        await reply_fn(
            f"⚠️ Free plan allows <b>{FREE_ALERT_LIMIT} "
            f"active alerts</b>.\n\n"
            f"Upgrade to Pro for unlimited alerts.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "⭐ Upgrade to Pro",
                    callback_data="upgrade"
                )
            ]])
        )
        return ConversationHandler.END

    _stamp_cooldown(user_id)
    context.user_data.clear()

    await reply_fn(
        "🔍 <b>Let's set up your alert.</b>\n\n"
        "What keywords should I watch for?\n\n"
        "<b>Tips:</b>\n"
        "• Use a job title: <code>Python developer</code>\n"
        "• Use a skill: <code>React, TypeScript</code>\n"
        "• Use multiple: <code>Django, FastAPI, Flask</code>\n\n"
        "Separate multiple keywords with commas — "
        "a job matching <i>any</i> of them will be sent to you.",
        parse_mode="HTML"
    )
    return ASK_KEYWORDS


async def received_keywords(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    keywords = update.message.text.strip()

    if len(keywords) < 2:
        await update.message.reply_text(
            "⚠️ Keywords too short. "
            "Try something like: <code>Python developer</code>",
            parse_mode="HTML"
        )
        return ASK_KEYWORDS

    if len(keywords) > 200:
        await update.message.reply_text(
            "⚠️ Keywords too long — keep it under 200 characters."
        )
        return ASK_KEYWORDS

    context.user_data["keywords"] = keywords

    # Suggest a label based on keywords
    first_kw = keywords.split(",")[0].strip().title()
    context.user_data["suggested_label"] = first_kw

    await update.message.reply_text(
        f"✅ Watching for: <b>{keywords}</b>\n\n"
        f"Give this alert a name so you can tell it apart "
        f"from others.\n\n"
        f"Suggested: <code>{first_kw} Jobs</code>\n\n"
        f"Send a name or /skip to use the suggestion.",
        parse_mode="HTML"
    )
    return ASK_LABEL


async def received_label(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    user_id = update.effective_user.id
    label   = update.message.text.strip()

    if len(label) > 50:
        await update.message.reply_text(
            "⚠️ Label too long — keep it under 50 characters."
        )
        return ASK_LABEL

    if alert_label_exists(user_id, label):
        await update.message.reply_text(
            f"⚠️ You already have an alert called "
            f"<b>{label}</b>.\n\nSend a different name:",
            parse_mode="HTML"
        )
        return ASK_LABEL

    context.user_data["label"] = label
    return await _ask_remote(update, context)


async def skip_label(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    suggested = context.user_data.get("suggested_label", "My Alert")
    label     = f"{suggested} Jobs"
    context.user_data["label"] = label
    return await _ask_remote(update, context)


async def _ask_remote(update, context):
    await update.message.reply_text(
        "🌍 <b>Remote only or open to on-site?</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🌍 Remote Only", callback_data="remote_yes"
                ),
                InlineKeyboardButton(
                    "🏢 Any Location", callback_data="remote_no"
                )
            ]
        ])
    )
    return ASK_REMOTE


async def received_remote(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query       = update.callback_query
    remote_only = query.data == "remote_yes"
    context.user_data["remote_only"] = remote_only
    await query.answer()

    label = "Remote only ✅" if remote_only else "Any location ✅"
    await query.message.reply_text(
        f"{label}\n\n"
        f"💼 <b>What type of role?</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "💼 Full-time", callback_data="type_full-time"
                ),
                InlineKeyboardButton(
                    "📝 Contract", callback_data="type_contract"
                ),
            ],
            [
                InlineKeyboardButton(
                    "⏰ Part-time", callback_data="type_part-time"
                ),
                InlineKeyboardButton(
                    "🔀 Any Type", callback_data="type_any"
                ),
            ]
        ])
    )
    return ASK_JOB_TYPE


async def received_job_type(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    raw_type = query.data.replace("type_", "")
    job_type = None if raw_type == "any" else raw_type
    context.user_data["job_type"] = job_type
    await query.answer()

    user_id = query.from_user.id
    pro     = is_pro(user_id)

    type_label = job_type.title() if job_type else "Any type ✅"
    await query.message.reply_text(
        f"{type_label}\n\n"
        f"💰 <b>Minimum salary?</b>\n\n"
        f"Send a number e.g. <code>80000</code> "
        f"or /skip to match all salaries.\n\n"
        + ("" if pro else
           "<i>🔒 Salary filter is a Pro feature — "
           "you can set it now and it activates when "
           "you upgrade.</i>"),
        parse_mode="HTML"
    )
    return ASK_SALARY


async def received_salary(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    text = update.message.text.strip().replace(",", "")
    try:
        salary = int(text)
        if salary < 1000:
            await update.message.reply_text(
                "⚠️ Please enter a full annual salary "
                "e.g. <code>80000</code>",
                parse_mode="HTML"
            )
            return ASK_SALARY
        if salary > 10_000_000:
            await update.message.reply_text(
                "⚠️ That salary seems too high — "
                "please check and try again."
            )
            return ASK_SALARY
        context.user_data["salary_min"] = salary
    except ValueError:
        await update.message.reply_text(
            "⚠️ Please send a number only "
            "e.g. <code>80000</code>",
            parse_mode="HTML"
        )
        return ASK_SALARY

    return await _ask_excludes(update, context)


async def skip_salary(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    context.user_data["salary_min"] = None
    return await _ask_excludes(update, context)


async def _ask_excludes(update, context):
    user_id = update.effective_user.id
    pro     = is_pro(user_id)

    await update.message.reply_text(
        "🚫 <b>Any keywords to exclude?</b>\n\n"
        "e.g. <code>senior, lead, manager</code> to filter "
        "out roles above your level.\n\n"
        "Send keywords to exclude or /skip to match everything.\n\n"
        + ("" if pro else
           "<i>🔒 Exclude filter is a Pro feature — "
           "set it now and it activates when you upgrade.</i>"),
        parse_mode="HTML"
    )
    return ASK_EXCLUDES


async def received_excludes(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    excludes = update.message.text.strip()
    if len(excludes) > 200:
        await update.message.reply_text(
            "⚠️ Too long — keep exclude keywords "
            "under 200 characters."
        )
        return ASK_EXCLUDES
    context.user_data["exclude_keywords"] = excludes
    return await _show_confirmation(update, context)


async def skip_excludes(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    context.user_data["exclude_keywords"] = None
    return await _show_confirmation(update, context)


# ─────────────────────────────────────────
# Confirmation step
# ─────────────────────────────────────────

async def _show_confirmation(update, context):
    """
    Show a full summary of the alert before saving.
    Gives the user a chance to review and catch mistakes.
    """
    d           = context.user_data
    keywords    = d.get("keywords",         "—")
    label       = d.get("label",            "My Alert")
    remote_only = d.get("remote_only",      True)
    job_type    = d.get("job_type",         None)
    salary_min  = d.get("salary_min",       None)
    excludes    = d.get("exclude_keywords", None)

    remote_str  = "Remote only" if remote_only else "Any location"
    type_str    = job_type.title() if job_type else "Any type"
    salary_str  = f"${salary_min:,}+" if salary_min else "Any salary"
    exclude_str = excludes if excludes else "None"

    await update.message.reply_text(
        f"📋 <b>Review your alert</b>\n\n"
        f"🏷 Name: <b>{label}</b>\n"
        f"🔑 Keywords: <b>{keywords}</b>\n"
        f"🌍 Location: <b>{remote_str}</b>\n"
        f"💼 Job type: <b>{type_str}</b>\n"
        f"💰 Min salary: <b>{salary_str}</b>\n"
        f"🚫 Exclude: <b>{exclude_str}</b>\n\n"
        f"Everything look right?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "✅ Save Alert", callback_data="confirm_alert"
                ),
                InlineKeyboardButton(
                    "❌ Cancel", callback_data="cancel_alert"
                )
            ]
        ])
    )
    return CONFIRM_ALERT


async def confirmed_alert(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """User confirmed — save to DB and celebrate."""
    query   = update.callback_query
    user_id = query.from_user.id
    await query.answer()

    d = context.user_data
    alert_id = add_alert(
        user_id          = user_id,
        keywords         = d.get("keywords"),
        label            = d.get("label"),
        remote_only      = d.get("remote_only", True),
        job_type         = d.get("job_type"),
        salary_min       = d.get("salary_min"),
        exclude_keywords = d.get("exclude_keywords")
    )

    pro      = is_pro(user_id)
    delivery = "the moment they post" if pro else "in your daily digest at 8AM"

    await query.message.reply_text(
        f"🎉 <b>Alert is live!</b>\n\n"
        f"🔔 <b>{d.get('label')}</b> is now active.\n\n"
        f"I'm scanning 6 job boards every 15 minutes.\n"
        f"Matching jobs will be delivered {delivery}.\n\n"
        + (
            "" if pro else
            "⚡ <i>Upgrade to Pro to get matches instantly "
            "instead of waiting for the daily digest.</i>\n\n"
        ) +
        f"Use /newalert to add another alert "
        f"or /myalerts to manage existing ones.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "➕ Add Another Alert",
                callback_data="new_alert"
            )],
            [InlineKeyboardButton(
                "📋 My Alerts",
                callback_data="my_alerts"
            )]
        ]) if pro else InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "⭐ Get Instant Delivery",
                callback_data="upgrade"
            )],
            [InlineKeyboardButton(
                "➕ Add Another Alert",
                callback_data="new_alert"
            )]
        ])
    )
    context.user_data.clear()
    return ConversationHandler.END


async def cancelled_alert(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()
    await query.message.reply_text(
        "❌ Alert cancelled.\n\n"
        "Use /newalert whenever you're ready."
    )
    context.user_data.clear()
    return ConversationHandler.END


async def cancel_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    await update.message.reply_text(
        "❌ Cancelled.\n\nUse /newalert to start again."
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# /myalerts
# ─────────────────────────────────────────

async def list_alerts(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Works from both command and callback query."""
    if update.callback_query:
        user_id  = update.callback_query.from_user.id
        reply_fn = update.callback_query.message.reply_text
        await update.callback_query.answer()
    else:
        user_id  = update.effective_user.id
        reply_fn = update.message.reply_text

    alerts = get_alerts(user_id)
    pro    = is_pro(user_id)

    if not alerts:
        await reply_fn(
            "You have no active alerts.\n\n"
            "Use /newalert to create your first one."
        )
        return

    text = "🔔 <b>Your Active Alerts</b>\n\n"
    for alert in alerts:
        stats       = get_match_stats(alert["id"])
        week_count  = get_weekly_match_count(alert["id"])
        label       = alert["label"] or alert["keywords"]
        keywords    = alert["keywords"]
        remote_str  = "Remote only" if alert["remote_only"] else "Any location"
        type_str    = alert["job_type"].title() \
                      if alert["job_type"] else "Any type"
        salary_str  = f"${alert['salary_min']:,}+" \
                      if alert["salary_min"] else "Any"
        exclude_str = alert["exclude_keywords"] or "None"

        text += (
            f"🔔 <b>{label}</b>\n"
            f"   🔑 {keywords}\n"
            f"   🌍 {remote_str} · {type_str}\n"
            f"   💰 Min salary: {salary_str}\n"
            f"   🚫 Exclude: {exclude_str}\n"
            f"   📊 {stats['total']} total · "
            f"{week_count} this week\n\n"
        )

    await reply_fn(
        text,
        parse_mode="HTML",
        reply_markup=_build_alerts_keyboard(alerts, pro)
    )


def _build_alerts_keyboard(
    alerts: list, pro: bool
) -> InlineKeyboardMarkup:
    """One row of actions per alert."""
    buttons = []
    for alert in alerts:
        label = (alert["label"] or alert["keywords"])[:18]
        buttons.append([
            InlineKeyboardButton(
                f"🗑 {label}",
                callback_data=f"delalert_{alert['id']}"
            ),
            InlineKeyboardButton(
                f"✏️ Edit",
                callback_data=f"editalert_{alert['id']}"
            )
        ])

    if not pro:
        buttons.append([
            InlineKeyboardButton(
                "⭐ Upgrade for Unlimited Alerts",
                callback_data="upgrade"
            )
        ])

    return InlineKeyboardMarkup(buttons)


# ─────────────────────────────────────────
# Delete alert
# ─────────────────────────────────────────

async def delete_alert_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """First tap — confirm before deleting."""
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    alert    = get_alert(alert_id)

    if not alert:
        await query.answer("Alert not found.")
        return

    label = alert["label"] or alert["keywords"]
    await query.answer()
    await query.edit_message_reply_markup(
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "✅ Yes, delete it",
                    callback_data=f"confirmdelalert_{alert_id}"
                ),
                InlineKeyboardButton(
                    "❌ Cancel",
                    callback_data=f"canceldelalert_{alert_id}"
                )
            ]
        ])
    )
    await query.message.reply_text(
        f"⚠️ <b>Delete alert — {label}?</b>\n\n"
        f"🔑 Keywords: {alert['keywords']}\n\n"
        f"This will stop all future matches for this alert.\n"
        f"Your match history will be preserved.",
        parse_mode="HTML"
    )


async def confirm_delete_alert(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    alert    = get_alert(alert_id)
    label    = (alert["label"] or alert["keywords"]) if alert else "Alert"

    delete_alert(alert_id, user_id)
    await query.answer("Alert deleted.")
    await query.edit_message_text(
        f"🗑 <b>{label}</b> has been deleted.\n\n"
        f"Use /newalert to create a new one.",
        parse_mode="HTML"
    )


async def cancel_delete_alert(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer("Cancelled.")
    await query.edit_message_text(
        "❌ Delete cancelled. Alert is still active.",
        parse_mode="HTML"
    )


# ─────────────────────────────────────────
# Edit alert
# ─────────────────────────────────────────

async def edit_alert_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Show edit options for an existing alert.
    Each field can be updated independently.
    """
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    alert    = get_alert(alert_id)
    await query.answer()

    if not alert:
        await query.message.reply_text("Alert not found.")
        return

    label = alert["label"] or alert["keywords"]
    await query.message.reply_text(
        f"✏️ <b>Edit alert — {label}</b>\n\n"
        f"What would you like to change?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🔑 Keywords",
                callback_data=f"editkw_{alert_id}"
            )],
            [InlineKeyboardButton(
                "🏷 Label",
                callback_data=f"editlabel_{alert_id}"
            )],
            [InlineKeyboardButton(
                "🌍 Remote preference",
                callback_data=f"editremote_{alert_id}"
            )],
            [InlineKeyboardButton(
                "💼 Job type",
                callback_data=f"edittype_{alert_id}"
            )],
            [InlineKeyboardButton(
                "💰 Salary minimum",
                callback_data=f"editsalary_{alert_id}"
            )],
            [InlineKeyboardButton(
                "🚫 Exclude keywords",
                callback_data=f"editexclude_{alert_id}"
            )],
            [InlineKeyboardButton(
                "❌ Cancel",
                callback_data="cancel_edit"
            )]
        ])
    )


async def cancel_edit_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer("Cancelled.")
    await query.edit_message_text("❌ Edit cancelled.")


# ─────────────────────────────────────────
# Seen job callback
# ─────────────────────────────────────────

async def mark_seen_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """
    Fired when user taps 'Mark Seen' on a job card.
    Marks the job as seen in DB and removes the button.
    """
    query   = update.callback_query
    job_id  = int(query.data.split("_")[1])
    user_id = query.from_user.id

    from db.database import mark_seen
    mark_seen(user_id, job_id)

    await query.answer("Marked as seen ✓")

    # Remove the Mark Seen button — keep Apply Now
    try:
        current_markup = query.message.reply_markup
        if current_markup and current_markup.inline_keyboard:
            new_buttons = []
            for row in current_markup.inline_keyboard:
                new_row = [
                    btn for btn in row
                    if not (btn.callback_data or "").startswith("seen_")
                ]
                if new_row:
                    new_buttons.append(new_row)
            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(new_buttons)
                if new_buttons else None
            )
    except Exception:
        pass  # Non-critical — button removal failing is acceptable


# ─────────────────────────────────────────
# Conversation handler
# ─────────────────────────────────────────

new_alert_conversation = ConversationHandler(
    entry_points=[
        CommandHandler("newalert", new_alert_start),
        CallbackQueryHandler(new_alert_start, pattern="^new_alert$")
    ],
    states={
        ASK_KEYWORDS: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_keywords
            )
        ],
        ASK_LABEL: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_label
            ),
            CommandHandler("skip", skip_label)
        ],
        ASK_REMOTE: [
            CallbackQueryHandler(
                received_remote,
                pattern="^remote_(yes|no)$"
            )
        ],
        ASK_JOB_TYPE: [
            CallbackQueryHandler(
                received_job_type,
                pattern="^type_"
            )
        ],
        ASK_SALARY: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_salary
            ),
            CommandHandler("skip", skip_salary)
        ],
        ASK_EXCLUDES: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_excludes
            ),
            CommandHandler("skip", skip_excludes)
        ],
        CONFIRM_ALERT: [
            CallbackQueryHandler(
                confirmed_alert,
                pattern="^confirm_alert$"
            ),
            CallbackQueryHandler(
                cancelled_alert,
                pattern="^cancel_alert$"
            )
        ]
    },
    fallbacks=[
        CommandHandler("cancel", cancel_command)
    ]
)
