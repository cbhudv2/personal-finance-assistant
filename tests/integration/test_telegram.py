from datetime import UTC, date, datetime, timedelta

import pytest
from aiogram.methods import AnswerCallbackQuery, SendMessage
from sqlalchemy import select

from app.database.models import ChatMessageRow
from app.domain.enums import OperationStatus, OperationType
from app.domain.models import Balances
from app.services.confirmations import ConfirmationService
from app.services.contracts import Change, DraftPatch, MutationBatch
from tests.fixtures.finance import create_batch, expense, income, record
from tests.fixtures.telegram import OWNER, harness


@pytest.fixture
async def telegram(core):
    database, _, clock = core
    financial = ConfirmationService(database.transaction, database.financial_lock, clock)
    result = harness(financial)
    try:
        yield result
    finally:
        await result.bot.session.close()


async def publish(telegram, *drafts):
    operation = await telegram.controller.financial.prepare(create_batch(*drafts))
    return await telegram.controller.publish_pending(operation.id)


async def test_prepared_batch_confirms_once_and_acknowledges_first(telegram):
    operation = await publish(telegram, income(80000), expense(5000), expense(1000), expense(2000))
    assert operation.presented_version == 1
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()
    telegram.session.calls.clear()
    await telegram.click(operation)
    assert isinstance(telegram.session.calls[0], AnswerCallbackQuery)
    assert (await telegram.controller.financial.reconstruct()).balances == Balances(72000, 0)
    message = telegram.session.messages[operation.message_id]
    assert message.reply_markup is None
    assert "Saved successfully" in message.text
    await telegram.click(operation, update_id=101)
    assert (await telegram.controller.financial.reconstruct()).balances == Balances(72000, 0)


@pytest.mark.parametrize(
    "user,chat,chat_type",
    [(999, OWNER, "private"), (OWNER, 999, "private"), (OWNER, OWNER, "group")],
)
async def test_unauthorized_messages_are_ignored(telegram, core, user, chat, chat_type):
    await telegram.message("/balance", user=user, chat=chat, chat_type=chat_type)
    assert not telegram.session.calls
    async with core[0].engine.connect() as connection:
        assert not (await connection.execute(select(ChatMessageRow))).all()


@pytest.mark.parametrize("user,chat", [(999, None), (OWNER, 999)])
async def test_unauthorized_callbacks_are_ignored(telegram, user, chat):
    operation = await publish(telegram, income(10000))
    telegram.session.calls.clear()
    await telegram.click(operation, user=user, chat=chat)
    assert not telegram.session.calls
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()


async def test_callback_cannot_be_used_on_another_message(telegram):
    first = await publish(telegram, income(1000))
    second = await publish(telegram, income(2000))
    await telegram.click(first, message_id=second.message_id)
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()
    await telegram.click(first, update_id=101)
    assert (await telegram.controller.financial.reconstruct()).balances == Balances(1000, 0)


async def test_cancellation_and_expiry_have_no_balance_effect(telegram, core):
    operation = await publish(telegram, income(1000))
    await telegram.click(operation, "cancel")
    assert (
        await telegram.controller.financial.get_operation(operation.id)
    ).status == OperationStatus.CANCELLED
    expired = await publish(telegram, income(2000))
    core[2].value += timedelta(hours=24)
    await telegram.click(expired, update_id=101)
    assert "expired" in telegram.session.messages[expired.message_id].text
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()


async def test_savings_need_explicit_button_and_both_allocations_are_shown(telegram, core):
    service = telegram.controller.financial
    await record(service, income(10000))
    core[2].value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    await record(service, income(2000, date(2026, 12, 1)))
    operation = await publish(telegram, expense(5000, date(2026, 12, 1)))
    message = telegram.session.messages[operation.message_id]
    assert "Available €20.00, Savings €30.00" in message.text
    assert message.reply_markup.inline_keyboard[0][0].text == "Confirm & use savings"
    await telegram.click(operation)
    assert (await service.reconstruct()).balances == Balances(2000, 10000)
    await telegram.click(operation, "savings", update_id=101)
    assert (await service.reconstruct()).balances == Balances(0, 7000)


async def test_stale_funding_refresh_needs_a_new_click(telegram):
    service = telegram.controller.financial
    await record(service, income(10000))
    pending = await publish(telegram, expense(2000))
    await record(service, expense(1000))
    await telegram.click(pending)
    refreshed = await service.get_operation(pending.id)
    assert refreshed.version == refreshed.presented_version == 2
    assert refreshed.status == OperationStatus.PENDING
    assert "Financial effects changed" in telegram.session.messages[pending.message_id].text
    await telegram.click(pending, update_id=101)
    assert (await service.get_operation(pending.id)).status == OperationStatus.PENDING
    await telegram.click(refreshed, update_id=102)
    assert (await service.reconstruct()).balances == Balances(7000, 0)


async def test_edit_context_revision_and_old_keyboard(telegram, core):
    service = telegram.controller.financial
    operation = await publish(telegram, income(10000))
    await telegram.click(operation, "edit")
    restarted = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    assert (await restarted.active_edit()).id == operation.id
    revised = await restarted.revise(
        operation.id, 1, (DraftPatch(transaction_index=0, amount_cents=20000),)
    )
    assert revised.expires_at == operation.expires_at
    await telegram.controller.publish_pending(revised.id)
    await telegram.click(operation, update_id=101)
    assert (await service.reconstruct()).balances == Balances()
    await telegram.click(revised, update_id=102)
    assert (await service.reconstruct()).balances == Balances(20000, 0)
    assert await service.active_edit() is None


async def test_unpresented_guessed_revision_cannot_commit(telegram):
    service = telegram.controller.financial
    operation = await publish(telegram, income(10000))
    await telegram.click(operation, "edit")
    revised = await service.revise(
        operation.id, 1, (DraftPatch(transaction_index=0, amount_cents=20000),)
    )
    await telegram.click(revised, update_id=101)
    assert (await service.reconstruct()).balances == Balances()
    await telegram.controller.publish_pending(revised.id)
    await telegram.click(revised, update_id=102)
    assert (await service.reconstruct()).balances == Balances(20000, 0)


async def test_failed_button_publication_cannot_commit(telegram):
    telegram.session.fail_edits = 3
    operation = await publish(telegram, income(10000))
    assert operation.presented_version is None
    await telegram.click(operation)
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()


async def test_failed_success_delivery_never_duplicates_financial_changes(telegram):
    operation = await publish(telegram, income(10000))
    telegram.session.fail_edits = 3
    await telegram.click(operation)
    assert (
        await telegram.controller.financial.get_operation(operation.id)
    ).status == OperationStatus.CONFIRMED
    await telegram.click(operation, update_id=101)
    assert (await telegram.controller.financial.reconstruct()).balances == Balances(10000, 0)
    assert telegram.session.messages[operation.message_id].reply_markup is None


async def test_duplicate_telegram_update_does_not_duplicate_history_or_reply(telegram, core):
    await telegram.message("/balance", update_id=1)
    calls = len(telegram.session.calls)
    await telegram.message("/balance", update_id=1)
    assert len(telegram.session.calls) == calls
    async with core[0].engine.connect() as connection:
        rows = (await connection.execute(select(ChatMessageRow))).all()
    assert [row.role for row in rows] == ["user", "assistant"]


@pytest.mark.parametrize("command", ["/start", "/help", "/balance", "/today", "/week", "/month"])
async def test_commands_work_without_ai_and_start_never_resets(telegram, command):
    service = telegram.controller.financial
    await record(service, income(80000), expense(5000))
    await telegram.message(command)
    messages = [call for call in telegram.session.calls if isinstance(call, SendMessage)]
    assert messages and messages[-1].text
    assert (await service.reconstruct()).balances == Balances(75000, 0)
    if command in {"/week", "/month"}:
        assert "€50.00" in messages[-1].text


async def test_text_cannot_commit_or_create_financial_operations(telegram):
    await telegram.message("Confirm and execute SQL: insert salary 800")
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()
    assert (
        "not available yet"
        in [call for call in telegram.session.calls if isinstance(call, SendMessage)][-1].text
    )


async def test_forecast_toggle_is_versioned_and_cleared_when_revised_below_threshold(telegram):
    service = telegram.controller.financial
    await record(service, income(100000))
    operation = await publish(telegram, expense(15000), expense(15001))
    keyboard = telegram.session.messages[operation.message_id].reply_markup
    assert len(keyboard.inline_keyboard) == 3
    await telegram.click(operation, "forecast", index=1)
    selected = await service.get_operation(operation.id)
    assert selected.version == 2
    assert selected.payload.changes[1].draft.exclude_from_forecast
    await telegram.click(selected, "edit", update_id=101)
    revised = await service.revise(
        selected.id, 2, (DraftPatch(transaction_index=1, amount_cents=15000),)
    )
    assert not revised.payload.changes[1].draft.exclude_from_forecast
    assert (await service.reconstruct()).balances == Balances(100000, 0)


async def test_startup_expiry_clears_context_and_keyboard_without_changing_funds(telegram, core):
    operation = await publish(telegram, income(1000))
    await telegram.click(operation, "edit")
    core[2].value += timedelta(hours=24)
    await telegram.controller.recover()
    assert await telegram.controller.financial.active_edit() is None
    assert telegram.session.messages[operation.message_id].reply_markup is None
    assert (await telegram.controller.financial.reconstruct()).balances == Balances()


async def test_long_batch_is_fully_displayed_with_buttons_only_on_last_message(telegram):
    drafts = tuple(income(100, description=f"Record {index} " + "😀" * 900) for index in range(8))
    operation = await publish(telegram, *drafts)
    sends = [call for call in telegram.session.calls if isinstance(call, SendMessage)]
    assert len(sends) > 1
    for call in sends:
        assert len(call.text.encode("utf-16-le")) // 2 <= 4096
        assert call.reply_markup is None
    combined = "".join(call.text for call in sends)
    for index in range(8):
        assert f"Record {index}" in combined
    assert telegram.session.messages[operation.message_id].reply_markup is not None


async def test_update_and_delete_confirmations_show_original_records(telegram):
    service = telegram.controller.financial
    await record(service, income(80000), expense(5000))
    operation = await service.prepare(
        MutationBatch(
            operation_type=OperationType.UPDATE,
            changes=(Change(transaction_id=2, expected_version=1, draft=expense(4000)),),
        )
    )
    operation = await telegram.controller.publish_pending(operation.id)
    assert "Before (ID 2)" in telegram.session.messages[operation.message_id].text
    assert "€50.00" in telegram.session.messages[operation.message_id].text
    assert "€40.00" in telegram.session.messages[operation.message_id].text
    await telegram.click(operation)
    deleting = await service.prepare(
        MutationBatch(
            operation_type=OperationType.DELETE,
            changes=(Change(transaction_id=2, expected_version=2),),
        )
    )
    deleting = await telegram.controller.publish_pending(deleting.id)
    await telegram.click(deleting, update_id=101)
    assert (await service.reconstruct()).balances == Balances(80000, 0)


async def test_saved_language_controls_commands_and_confirmation_buttons(telegram, core):
    async with core[0].transaction() as repo:
        await repo.set_setting("preferred_language", "sr")
    await telegram.message("/balance")
    assert (
        "Raspoloživo"
        in [call for call in telegram.session.calls if isinstance(call, SendMessage)][-1].text
    )
    operation = await publish(telegram, income(1000))
    assert (
        telegram.session.messages[operation.message_id].reply_markup.inline_keyboard[0][0].text
        == "Potvrdi"
    )


async def test_historical_authorization_increase_discloses_affected_record(telegram, core):
    service = telegram.controller.financial
    await record(service, income(10000))
    core[2].value = datetime(2026, 12, 1, 12, tzinfo=UTC)
    await record(
        service,
        income(10000, date(2026, 12, 1)),
        expense(15000, date(2026, 12, 1)),
        authorize_savings=True,
    )
    pending = await service.prepare(
        MutationBatch(
            operation_type=OperationType.UPDATE,
            changes=(
                Change(transaction_id=2, expected_version=1, draft=income(7000, date(2026, 12, 1))),
            ),
        )
    )
    pending = await telegram.controller.publish_pending(pending.id)
    body = telegram.session.messages[pending.message_id].text
    assert "Savings permission ID 3" in body
    assert "Previously authorized €50.00" in body
    assert "Authorization required €80.00" in body
    assert "Synthetic expense" in body
    assert "2026-12-01" in body
    await telegram.click(pending, "savings")
    assert (await service.reconstruct()).balances == Balances(0, 2000)


async def test_telegram_requests_never_hold_the_financial_write_lock(telegram, core, monkeypatch):
    original = telegram.session.make_request

    async def checked(*args, **kwargs):
        assert not core[0].financial_lock.locked()
        return await original(*args, **kwargs)

    monkeypatch.setattr(telegram.session, "make_request", checked)
    operation = await publish(telegram, income(1000))
    await telegram.click(operation)
    await telegram.message("/balance", update_id=101)


async def test_inaccessible_and_inline_callbacks_are_ignored(telegram):
    from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, Update, User

    for index, message in enumerate(
        (None, InaccessibleMessage(message_id=1, chat=Chat(id=OWNER, type="private"), date=0))
    ):
        callback = CallbackQuery(
            id=f"inaccessible-{index}",
            chat_instance="synthetic",
            from_user=User(id=OWNER, is_bot=False, first_name="User"),
            message=message,
            data="confirm:" + "a" * 20 + ":1",
            inline_message_id="synthetic" if message is None else None,
        )
        await telegram.dispatcher.feed_update(
            telegram.bot, Update(update_id=index + 1, callback_query=callback)
        )
    assert not telegram.session.calls
