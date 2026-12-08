from dataclasses import replace

from aiogram.methods import SendMessage

from app.services.confirmations import ConfirmationService
from tests.fixtures.finance import create_batch, expense, income, record
from tests.fixtures.nararouter import agent_for, final
from tests.fixtures.telegram import harness


async def test_ai_reply_is_formatted_and_visible_text_is_saved_to_history(core):
    financial = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    client = harness(financial)
    try:
        async with agent_for(
            financial, [final("help", "## Hello\n\nI can **track expenses**.")]
        ) as (agent, _):
            client.controller.interpreter = agent
            await client.message("Hello")
        sent = [call for call in client.session.calls if isinstance(call, SendMessage)]
        assert len(sent) == 1 and sent[0].parse_mode is None
        assert sent[0].text == "Hello\n\nI can track expenses."
        assert [entity.type for entity in sent[0].entities] == ["bold", "bold"]
        async with financial.unit_of_work() as repo:
            history = await repo.chat_history(100, 15)
        assert history[-1].content == sent[0].text
    finally:
        await client.bot.session.close()


async def test_financial_confirmation_keeps_literal_description_and_buttons(core):
    financial = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    client = harness(financial)
    try:
        await record(financial, income(10000))
        description = "**Rent** <b> & €9.00"
        operation = await financial.prepare(
            create_batch(replace(expense(900), description=description))
        )
        operation = await client.controller.publish_pending(operation.id)
        message = client.session.messages[operation.message_id]
        assert description in message.text and not message.entities
        assert message.reply_markup and operation.presented_version == operation.version
        await client.click(operation)
        assert (await financial.reconstruct()).balances.total_cents == 9100
    finally:
        await client.bot.session.close()


async def test_long_formatted_reply_uses_valid_independent_message_entities(core):
    financial = ConfirmationService(core[0].transaction, core[0].financial_lock, core[2])
    client = harness(financial)
    try:
        text = "😀 **€800** " * 900
        messages = await client.controller.send(text, formatted=True)
        assert len(messages) > 1
        assert "".join(message.text for message in messages) == ("😀 €800 " * 900).rstrip()
        for message in messages:
            units = len(message.text.encode("utf-16-le")) // 2
            assert units <= 4000
            assert all(entity.offset + entity.length <= units for entity in message.entities or [])
    finally:
        await client.bot.session.close()
