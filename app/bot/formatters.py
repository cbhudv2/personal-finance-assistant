"""Plain-text localized Telegram presentation; no model-generated confirmations."""

import json
from datetime import date

from app.domain.enums import TransactionType
from app.domain.models import Balances, Transaction, TransactionDraft
from app.localization import catalog as catalog
from app.localization import money as money
from app.localization import split_text as split_text
from app.services.contracts import ConfirmationView
from app.services.reports import Summary, summarize
from app.services.transactions import LOCAL_TIMEZONE


def balance_text(balances: Balances, language: str) -> str:
    text = catalog(language)
    return "\n".join(
        (
            f"{text['available']}: {money(balances.available_cents)}",
            f"{text['savings']}: {money(balances.savings_cents)}",
            f"{text['total']}: {money(balances.total_cents)}",
        )
    )


def draft_text(draft: TransactionDraft, language: str) -> str:
    text = catalog(language)
    kind = text["income"] if draft.type == TransactionType.INCOME else text["expense"]
    category = f" | {text[draft.category.value]}" if draft.category else ""
    description = json.dumps(draft.description, ensure_ascii=False)
    result = (
        f"{kind} {money(draft.amount_cents)} | "
        f"{draft.transaction_date.isoformat()}{category}\n{description}"
    )
    if draft.type == TransactionType.EXPENSE and draft.amount_cents > 15000:
        result += (
            f"\n{text['forecast']}: {text['yes'] if draft.exclude_from_forecast else text['no']}"
        )
    return result


def summary_text(summary: Summary, language: str, *, weekly: bool = False) -> str:
    text = catalog(language)
    rows = [f"{text['week' if weekly else 'month']}: {summary.start_date} – {summary.end_date}"]
    if not weekly:
        rows.append(f"{text['income']}: {money(summary.income_cents)}")
    rows.append(f"{text['expense']}: {money(summary.expense_cents)}")
    rows.extend(
        f"{text[category.value]}: {money(amount)}" for category, amount in summary.categories
    )
    if not weekly:
        rows.append(f"{text['net']}: {money(summary.net_cents)}")
    return "\n".join(rows)


def confirmation_text(view: ConfirmationView, language: str) -> str:
    text = catalog(language)
    operation = view.operation
    rows = [
        f"{text[operation.payload.operation_type.value]} | "
        f"{text['records']}: {len(operation.payload.changes)}"
    ]
    originals = {item.id: item for item in view.originals}
    shown = []
    for index, change in enumerate(operation.payload.changes):
        kind = change.operation_type or operation.payload.operation_type
        rows.append(f"\n#{index + 1} {text[kind.value]}")
        if change.transaction_id is not None:
            original = originals[change.transaction_id]
            rows.append(
                f"{text['before']} (ID {original.id}):\n{draft_text(original.draft, language)}"
            )
        if change.draft is not None:
            rows.append(f"{text['after']}:\n{draft_text(change.draft, language)}")
            shown.append(change.draft)
        elif change.transaction_id is not None:
            shown.append(originals[change.transaction_id].draft)
    # Totals are authoritative deterministic backend aggregates, never AI arithmetic.
    summary = summarize(
        tuple(Transaction(index + 1, draft) for index, draft in enumerate(shown)),
        date.min,
        date.max,
    )
    rows.extend(
        (
            f"\n{text['shown_totals']}:",
            f"{text['income']}: {money(summary.income_cents)}",
            f"{text['expense']}: {money(summary.expense_cents)}",
        )
    )
    for funding in operation.preview.effects.funding:
        rows.append(
            f"{text['funding']} {display_reference(funding.reference)}: "
            f"{text['available']} {money(funding.available_cents)}, "
            f"{text['savings']} {money(funding.savings_cents)}"
        )
    for authorization in operation.preview.effects.authorizations:
        rows.append(
            f"{text['authorization']} {display_reference(authorization.reference)}: "
            f"{text['previous']} {money(authorization.previous_cents)}, "
            f"{text['required']} {money(authorization.required_cents)}"
        )
        for affected in view.affected_transactions:
            if authorization.reference == f"transaction:{affected.id}":
                rows.append(draft_text(affected.draft, language))
    rows.extend(
        (
            balance_text(operation.preview.effects.balances, language),
            f"{text['expiry']}: {operation.expires_at.astimezone(LOCAL_TIMEZONE).isoformat()}",
            text["batch"],
        )
    )
    return "\n".join(rows)


def display_reference(reference: str) -> str:
    kind, identifier = reference.split(":", maxsplit=1)
    return f"#{int(identifier) + 1}" if kind == "new" else f"ID {identifier}"


def confirmation_parts(view: ConfirmationView, language: str) -> list[str]:
    text = catalog(language)
    chunks = split_text(confirmation_text(view, language))
    prefix = f"{text['pending']} #{view.operation.id} v{view.operation.version}"
    return [
        f"{prefix}\n{text['part']} {index + 1}/{len(chunks)}\n{chunk}"
        for index, chunk in enumerate(chunks)
    ]
