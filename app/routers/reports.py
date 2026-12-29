"""Summary reporting endpoints."""

from datetime import date

from fastapi import APIRouter, Query

from app.core.constants import DEFAULT_CURRENCY
from app.core.deps import CurrentUser, DbSession
from app.core.exceptions import BadRequestError
from app.schemas.report import ReportSummaryResponse
from app.services import report_service

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("/summary", response_model=ReportSummaryResponse)
async def get_report_summary(
    current_user: CurrentUser,
    db: DbSession,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    currency: str = Query(default=DEFAULT_CURRENCY, min_length=3, max_length=3),
) -> ReportSummaryResponse:
    """Return invoice and wallet ledger summary totals for a date range."""
    if start_date and end_date and start_date > end_date:
        raise BadRequestError("start_date must be on or before end_date")

    return await report_service.get_summary_report(
        db,
        tenant_id=current_user.tenant_id,
        currency=currency,
        start_date=start_date,
        end_date=end_date,
    )
