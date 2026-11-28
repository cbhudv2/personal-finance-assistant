import json

from app.domain.models import MonthlyClosing
from app.localization import catalog, money, percentage
from app.services.calendar_reports import CalendarReport
from app.services.intelligence_contracts import CategoryChange, HighestSpendingMonth, SavingsChange
from app.services.scheduled import JobType


def closing_text(closing: MonthlyClosing, language: str) -> str:
    text = catalog(language)
    return text["closing_notice"].format(
        month=closing.month,
        amount=money(closing.transferred_cents),
        savings=money(closing.closing_savings_cents),
    )


def calendar_report_text(report: CalendarReport, language: str) -> str:
    text = catalog(language)
    monthly = report.job_type == JobType.MONTHLY_REPORT
    rows = [
        text["monthly_report" if monthly else "weekly_report"],
        f"{report.summary.start_date} – {report.summary.end_date}",
        f"{text['report_cutoff']}: {report.cutoff.isoformat()}",
    ]
    if report.recomputed:
        rows.append(text["report_recomputed"])
    if monthly:
        rows.append(f"{text['income']}: {money(report.summary.income_cents)}")
    rows.append(f"{text['expense']}: {money(report.summary.expense_cents)}")
    rows.extend(
        f"{text[category.value]}: {money(amount)}" for category, amount in report.summary.categories
    )
    if monthly:
        rate = report.savings_rate * 100 if report.savings_rate is not None else None
        rows.extend(
            (
                f"{text['net']}: {money(report.summary.net_cents)}",
                f"{text['savings_rate']}: {percentage(rate)}",
            )
        )
        if report.savings_at_closing_cents is not None:
            rows.append(f"{text['savings_at_closing']}: {money(report.savings_at_closing_cents)}")
    if report.biggest:
        item = report.biggest
        rows.append(
            f"{text['biggest_expense']}: {money(item.draft.amount_cents)} "
            f"(ID {item.id}, {item.draft.transaction_date}, "
            f"{json.dumps(item.draft.description, ensure_ascii=False)})"
        )
    maximum = max((amount for _, amount in report.summary.categories), default=0)
    if maximum:
        labels = ", ".join(
            text[category.value]
            for category, amount in report.summary.categories
            if amount == maximum
        )
        rows.append(f"{text['largest_category']}: {labels} ({money(maximum)})")
    if report.previous_expense_cents is not None:
        rows.extend(
            (
                f"{text['previous_week_expenses']}: {money(report.previous_expense_cents)}",
                f"{text['expense_change']}: {money(report.expense_change_cents or 0)} "
                f"({percentage(report.expense_change_percent)})",
                text["comparison_known_records"],
            )
        )
    if report.observations:
        rows.append(text["insights_heading"])
    for observation in report.observations:
        if isinstance(observation, CategoryChange):
            rows.append(
                text["category_change_observation"].format(
                    category=text[observation.category.value],
                    previous=money(observation.previous_cents),
                    current=money(observation.current_cents),
                    delta=money(observation.change.absolute_change_cents),
                    percent=percentage(observation.change.percentage_change),
                    start=observation.comparison_period.start_date,
                    end=observation.comparison_period.end_date,
                )
            )
        elif isinstance(observation, SavingsChange):
            rows.append(
                text["savings_change_observation"].format(
                    previous=money(observation.previous_cents),
                    current=money(observation.current_cents),
                    delta=money(observation.change.absolute_change_cents),
                    start=observation.comparison_period.start_date,
                    end=observation.comparison_period.end_date,
                )
            )
        elif isinstance(observation, HighestSpendingMonth):
            rows.append(
                text["highest_month_observation"].format(
                    months=", ".join(observation.months), amount=money(observation.amount_cents)
                )
            )
    return "\n".join(rows)
