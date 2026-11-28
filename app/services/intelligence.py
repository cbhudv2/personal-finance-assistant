from app.services.forecasting import build_forecast
from app.services.insights import build_insights, compare
from app.services.intelligence_contracts import (
    ComparePeriods,
    ForecastResult,
    InsightsResult,
    PeriodComparison,
    PurchaseForecast,
    SpendingInsights,
)
from app.services.transactions import FinancialService


class IntelligenceService:
    def __init__(self, financial: FinancialService) -> None:
        self.financial = financial

    async def forecast(self, query: PurchaseForecast) -> ForecastResult:
        return build_forecast(await self.financial.analytics_snapshot(), query)

    async def compare(self, query: ComparePeriods) -> PeriodComparison:
        return compare(await self.financial.analytics_snapshot(), query)

    async def insights(self, query: SpendingInsights) -> InsightsResult:
        return build_insights(await self.financial.analytics_snapshot(), query)
