### `handlers/filters.py`
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ContextTypes, ConversationHandler,
    MessageHandler, CallbackQueryHandler,
    CommandHandler, filters
)
from db.database import (
    get_alert, update_alert, is_pro,
    alert_label_exists
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Conversation states
# ─────────────────────────────────────────
(
    EDIT_KEYWORDS,
    EDIT_LABEL,
    EDIT_REMOTE,
    EDIT_JOB_TYPE,
    EDIT_SALARY,
    EDIT_EXCLUDES,
) = range(10, 16)  # start at 10 to avoid collision with alerts.py states


# ─────────────────────────────────────────
# Shared helpers
# ─────────────────────────────────────────

def _get_alert_safe(alert_id: int, user_id: int):
    """
    Fetch alert and verify ownership.
    Returns alert dict or None if not found / not owned.
    """
    alert = get_alert(alert_id)
    if not alert:
        return None
    if alert["user_id"] != user_id:
        return None
    return alert


async def _edit_cancelled(update, context):
    await update.message.reply_text(
        "❌ Edit cancelled.\n\n"
        "Use /myalerts to manage your alerts."
    )
    context.user_data.clear()
    return ConversationHandler.END


async def _save_and_confirm(
    update, context,
    alert_id: int,
    field: str,
    value,
    display_label: str,
    display_value: str
):
    """
    Save a single field update to DB and
    send a confirmation message.
    Shared by all edit handlers.
    """
    user_id = update.effective_user.id
    update_alert(alert_id, user_id, **{field: value})

    await update.message.reply_text(
        f"✅ <b>{display_label} updated.</b>\n\n"
        f"New value: <b>{display_value}</b>\n\n"
        f"Use /myalerts to see your updated alert "
        f"or continue editing.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📋 My Alerts",
                callback_data="my_alerts"
            )
        ]])
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# Edit keywords
# ─────────────────────────────────────────

async def edit_keywords_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    await query.answer()

    alert = _get_alert_safe(alert_id, user_id)
    if not alert:
        await query.message.reply_text("Alert not found.")
        return ConversationHandler.END

    context.user_data["edit_alert_id"] = alert_id

    await query.message.reply_text(
        f"🔑 <b>Edit Keywords</b>\n\n"
        f"Current: <b>{alert['keywords']}</b>\n\n"
        f"Send your new keywords.\n"
        f"Separate multiple with commas:\n"
        f"<code>Python, Django, FastAPI</code>\n\n"
        f"Or /cancel to go back.",
        parse_mode="HTML"
    )
    return EDIT_KEYWORDS


async def received_edit_keywords(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    keywords = update.message.text.strip()
    alert_id = context.user_data.get("edit_alert_id")

    if not alert_id:
        await update.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    if len(keywords) < 2:
        await update.message.reply_text(
            "⚠️ Too short. Send at least one keyword:\n"
            "<code>Python developer</code>",
            parse_mode="HTML"
        )
        return EDIT_KEYWORDS

    if len(keywords) > 200:
        await update.message.reply_text(
            "⚠️ Too long — keep keywords under 200 characters."
        )
        return EDIT_KEYWORDS

    return await _save_and_confirm(
        update, context,
        alert_id     = alert_id,
        field        = "keywords",
        value        = keywords,
        display_label = "Keywords",
        display_value = keywords
    )


# ─────────────────────────────────────────
# Edit label
# ─────────────────────────────────────────

async def edit_label_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    await query.answer()

    alert = _get_alert_safe(alert_id, user_id)
    if not alert:
        await query.message.reply_text("Alert not found.")
        return ConversationHandler.END

    context.user_data["edit_alert_id"] = alert_id

    await query.message.reply_text(
        f"🏷 <b>Edit Label</b>\n\n"
        f"Current: <b>{alert['label'] or 'None'}</b>\n\n"
        f"Send a new name for this alert.\n"
        f"Example: <code>Backend Jobs</code>\n\n"
        f"Or /cancel to go back.",
        parse_mode="HTML"
    )
    return EDIT_LABEL


async def received_edit_label(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    label    = update.message.text.strip()
    alert_id = context.user_data.get("edit_alert_id")
    user_id  = update.effective_user.id

    if not alert_id:
        await update.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    if len(label) > 50:
        await update.message.reply_text(
            "⚠️ Label too long — keep it under 50 characters."
        )
        return EDIT_LABEL

    # Check duplicate — exclude current alert from check
    existing = alert_label_exists(user_id, label)
    current  = get_alert(alert_id)
    if existing and current and current["label"] != label:
        await update.message.reply_text(
            f"⚠️ You already have an alert called "
            f"<b>{label}</b>.\n\nSend a different name:",
            parse_mode="HTML"
        )
        return EDIT_LABEL

    return await _save_and_confirm(
        update, context,
        alert_id      = alert_id,
        field         = "label",
        value         = label,
        display_label = "Label",
        display_value = label
    )


# ─────────────────────────────────────────
# Edit remote preference
# ─────────────────────────────────────────

async def edit_remote_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    await query.answer()

    alert = _get_alert_safe(alert_id, user_id)
    if not alert:
        await query.message.reply_text("Alert not found.")
        return ConversationHandler.END

    context.user_data["edit_alert_id"] = alert_id
    current = "Remote only" if alert["remote_only"] else "Any location"

    await query.message.reply_text(
        f"🌍 <b>Edit Location Preference</b>\n\n"
        f"Current: <b>{current}</b>\n\n"
        f"Choose your preference:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🌍 Remote Only",
                    callback_data="editremoteval_yes"
                ),
                InlineKeyboardButton(
                    "🏢 Any Location",
                    callback_data="editremoteval_no"
                )
            ]
        ])
    )
    return EDIT_REMOTE


async def received_edit_remote(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query       = update.callback_query
    remote_only = query.data == "editremoteval_yes"
    alert_id    = context.user_data.get("edit_alert_id")
    user_id     = query.from_user.id
    await query.answer()

    if not alert_id:
        await query.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    update_alert(alert_id, user_id, remote_only=int(remote_only))
    display = "Remote only" if remote_only else "Any location"

    await query.message.reply_text(
        f"✅ <b>Location preference updated.</b>\n\n"
        f"New value: <b>{display}</b>\n\n"
        f"Use /myalerts to see your updated alert.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📋 My Alerts",
                callback_data="my_alerts"
            )
        ]])
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# Edit job type
# ─────────────────────────────────────────

async def edit_type_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    await query.answer()

    alert = _get_alert_safe(alert_id, user_id)
    if not alert:
        await query.message.reply_text("Alert not found.")
        return ConversationHandler.END

    context.user_data["edit_alert_id"] = alert_id
    current = alert["job_type"].title() if alert["job_type"] else "Any type"

    await query.message.reply_text(
        f"💼 <b>Edit Job Type</b>\n\n"
        f"Current: <b>{current}</b>\n\n"
        f"Choose the role type you want:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "💼 Full-time",
                    callback_data="edittypeval_full-time"
                ),
                InlineKeyboardButton(
                    "📝 Contract",
                    callback_data="edittypeval_contract"
                )
            ],
            [
                InlineKeyboardButton(
                    "⏰ Part-time",
                    callback_data="edittypeval_part-time"
                ),
                InlineKeyboardButton(
                    "🔀 Any Type",
                    callback_data="edittypeval_any"
                )
            ]
        ])
    )
    return EDIT_JOB_TYPE


async def received_edit_type(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    raw_type = query.data.replace("edittypeval_", "")
    job_type = None if raw_type == "any" else raw_type
    alert_id = context.user_data.get("edit_alert_id")
    user_id  = query.from_user.id
    await query.answer()

    if not alert_id:
        await query.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    update_alert(alert_id, user_id, job_type=job_type)
    display = job_type.title() if job_type else "Any type"

    await query.message.reply_text(
        f"✅ <b>Job type updated.</b>\n\n"
        f"New value: <b>{display}</b>\n\n"
        f"Use /myalerts to see your updated alert.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📋 My Alerts",
                callback_data="my_alerts"
            )
        ]])
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# Edit salary minimum
# ─────────────────────────────────────────

async def edit_salary_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    await query.answer()

    alert = _get_alert_safe(alert_id, user_id)
    if not alert:
        await query.message.reply_text("Alert not found.")
        return ConversationHandler.END

    pro = is_pro(user_id)
    context.user_data["edit_alert_id"] = alert_id
    current = (
        f"${alert['salary_min']:,}"
        if alert["salary_min"] else "None"
    )

    await query.message.reply_text(
        f"💰 <b>Edit Salary Minimum</b>\n\n"
        f"Current: <b>{current}</b>\n\n"
        f"Send your minimum annual salary:\n"
        f"<code>80000</code>\n\n"
        f"Or /clear to remove the filter.\n\n"
        + ("" if pro else
           "<i>🔒 Salary filter activates when "
           "you upgrade to Pro.</i>"),
        parse_mode="HTML"
    )
    return EDIT_SALARY


async def received_edit_salary(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    text     = update.message.text.strip().replace(",", "")
    alert_id = context.user_data.get("edit_alert_id")

    if not alert_id:
        await update.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    try:
        salary = int(text)
        if salary < 1000:
            await update.message.reply_text(
                "⚠️ Please enter a full annual salary.\n"
                "Example: <code>80000</code>",
                parse_mode="HTML"
            )
            return EDIT_SALARY
        if salary > 10_000_000:
            await update.message.reply_text(
                "⚠️ That salary seems too high. "
                "Please check and try again."
            )
            return EDIT_SALARY
    except ValueError:
        await update.message.reply_text(
            "⚠️ Numbers only please.\n"
            "Example: <code>80000</code>",
            parse_mode="HTML"
        )
        return EDIT_SALARY

    return await _save_and_confirm(
        update, context,
        alert_id      = alert_id,
        field         = "salary_min",
        value         = salary,
        display_label = "Salary minimum",
        display_value = f"${salary:,}+"
    )


async def clear_salary(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Remove salary filter entirely."""
    alert_id = context.user_data.get("edit_alert_id")
    user_id  = update.effective_user.id

    if not alert_id:
        await update.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    update_alert(alert_id, user_id, salary_min=None)
    await update.message.reply_text(
        "✅ <b>Salary filter removed.</b>\n\n"
        "This alert will now match all salary ranges.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📋 My Alerts",
                callback_data="my_alerts"
            )
        ]])
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# Edit exclude keywords
# ─────────────────────────────────────────

async def edit_excludes_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query    = update.callback_query
    alert_id = int(query.data.split("_")[1])
    user_id  = query.from_user.id
    await query.answer()

    alert = _get_alert_safe(alert_id, user_id)
    if not alert:
        await query.message.reply_text("Alert not found.")
        return ConversationHandler.END

    pro = is_pro(user_id)
    context.user_data["edit_alert_id"] = alert_id
    current = alert["exclude_keywords"] or "None"

    await query.message.reply_text(
        f"🚫 <b>Edit Exclude Keywords</b>\n\n"
        f"Current: <b>{current}</b>\n\n"
        f"Send keywords to exclude, separated by commas:\n"
        f"<code>senior, lead, manager, Java</code>\n\n"
        f"Or /clear to remove all excludes.\n\n"
        + ("" if pro else
           "<i>🔒 Exclude filter activates when "
           "you upgrade to Pro.</i>"),
        parse_mode="HTML"
    )
    return EDIT_EXCLUDES


async def received_edit_excludes(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    excludes = update.message.text.strip()
    alert_id = context.user_data.get("edit_alert_id")

    if not alert_id:
        await update.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    if len(excludes) > 200:
        await update.message.reply_text(
            "⚠️ Too long — keep exclude keywords "
            "under 200 characters."
        )
        return EDIT_EXCLUDES

    return await _save_and_confirm(
        update, context,
        alert_id      = alert_id,
        field         = "exclude_keywords",
        value         = excludes,
        display_label = "Exclude keywords",
        display_value = excludes
    )


async def clear_excludes(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    """Remove all exclude keywords."""
    alert_id = context.user_data.get("edit_alert_id")
    user_id  = update.effective_user.id

    if not alert_id:
        await update.message.reply_text(
            "Something went wrong. Use /myalerts to try again."
        )
        return ConversationHandler.END

    update_alert(alert_id, user_id, exclude_keywords=None)
    await update.message.reply_text(
        "✅ <b>Exclude keywords removed.</b>\n\n"
        "This alert will now match all jobs "
        "regardless of content.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📋 My Alerts",
                callback_data="my_alerts"
            )
        ]])
    )
    context.user_data.clear()
    return ConversationHandler.END


# ─────────────────────────────────────────
# Conversation handler
# ─────────────────────────────────────────

edit_alert_conversation = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(
            edit_keywords_callback, pattern="^editkw_"
        ),
        CallbackQueryHandler(
            edit_label_callback,    pattern="^editlabel_"
        ),
        CallbackQueryHandler(
            edit_remote_callback,   pattern="^editremote_"
        ),
        CallbackQueryHandler(
            edit_type_callback,     pattern="^edittype_"
        ),
        CallbackQueryHandler(
            edit_salary_callback,   pattern="^editsalary_"
        ),
        CallbackQueryHandler(
            edit_excludes_callback, pattern="^editexclude_"
        ),
    ],
    states={
        EDIT_KEYWORDS: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_edit_keywords
            )
        ],
        EDIT_LABEL: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_edit_label
            )
        ],
        EDIT_REMOTE: [
            CallbackQueryHandler(
                received_edit_remote,
                pattern="^editremoteval_"
            )
        ],
        EDIT_JOB_TYPE: [
            CallbackQueryHandler(
                received_edit_type,
                pattern="^edittypeval_"
            )
        ],
        EDIT_SALARY: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_edit_salary
            ),
            CommandHandler("clear", clear_salary)
        ],
        EDIT_EXCLUDES: [
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                received_edit_excludes
            ),
            CommandHandler("clear", clear_excludes)
        ],
    },
    fallbacks=[
        CommandHandler("cancel", _edit_cancelled)
    ]
)
