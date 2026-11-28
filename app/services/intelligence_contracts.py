from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from app.domain.enums import Category
from app.domain.money import MAX_CENTS
from app.services.contracts import StrictModel


class Period(StrictModel):
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def chronological(self) -> Self:
        if self.start_date > self.end_date:
            raise ValueError("Start date must not follow end date")
        return self


class ComparePeriods(StrictModel):
    first_period: Period
    second_period: Period


class PurchaseForecast(StrictModel):
    purchase_price_cents: int = Field(gt=0, le=MAX_CENTS)
    purchase_description: str | None = Field(default=None, min_length=1, max_length=512)


class SpendingInsights(Period):
    comparison_period: Period | None = None


@dataclass(frozen=True)
class PeriodTotals:
    period: Period
    income_cents: int
    expenses_cents: int
    net_savings_cents: int
    count: int
    category_cents: dict[str, int]
    fully_tracked: bool


@dataclass(frozen=True)
class ChangeMetric:
    absolute_change_cents: int
    percentage_change: Decimal | None


@dataclass(frozen=True)
class PeriodComparison:
    first_period: PeriodTotals
    second_period: PeriodTotals
    income: ChangeMetric
    expenses: ChangeMetric
    net_savings: ChangeMetric
    categories: dict[str, ChangeMetric]
    same_calendar_days: bool


@dataclass(frozen=True)
class ForecastMonth:
    month: str
    income_cents: int
    expenses_cents: int
    excluded_expenses_cents: int
    adjusted_savings_cents: int


type ForecastStatus = Literal[
    "affordable_now", "available", "insufficient_history", "nonpositive_pace"
]


@dataclass(frozen=True)
class ForecastResult:
    purchase_price_cents: int
    current_savings_cents: int
    remaining_amount_cents: int
    average_monthly_savings_cents: Decimal | None
    history_months: tuple[ForecastMonth, ...]
    history_months_used: int
    estimated_months: Decimal | None
    required_monthly_closings: int | None
    estimated_affordable_date: date | None
    affordable_now: bool
    limited_history: bool
    forecast_status: ForecastStatus
    date_out_of_range: bool = False
    assumption: str = "Historical savings pace continues; this is not a guarantee."


@dataclass(frozen=True)
class LargestExpense:
    period: Period
    transaction_id: int
    amount_cents: int
    transaction_date: date
    description: str
    category: Category | None
    tie_count: int
    kind: Literal["largest_expense"] = "largest_expense"


@dataclass(frozen=True)
class CategoryLeaders:
    period: Period
    categories: tuple[Category, ...]
    amount_per_category_cents: int
    total_expenses_cents: int
    share_per_category_percent: Decimal
    kind: Literal["largest_category"] = "largest_category"


@dataclass(frozen=True)
class CategoryChange:
    period: Period
    comparison_period: Period
    category: Category
    current_cents: int
    previous_cents: int
    change: ChangeMetric
    kind: Literal["category_change"] = "category_change"


@dataclass(frozen=True)
class SavingsChange:
    period: Period
    comparison_period: Period
    current_cents: int
    previous_cents: int
    change: ChangeMetric
    kind: Literal["net_savings_change"] = "net_savings_change"


@dataclass(frozen=True)
class HighestSpendingMonth:
    period: Period
    months: tuple[str, ...]
    amount_cents: int
    monthly_expenses_cents: dict[str, int]
    kind: Literal["highest_spending_month"] = "highest_spending_month"


type Observation = (
    LargestExpense | CategoryLeaders | CategoryChange | SavingsChange | HighestSpendingMonth
)


@dataclass(frozen=True)
class InsightsResult:
    period: Period
    comparison_period: Period | None
    comparison_supported: bool
    observations: tuple[Observation, ...]
