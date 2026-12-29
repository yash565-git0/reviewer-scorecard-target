"""Invoice CRUD, workflow transitions, payout, refund, and bulk lookup endpoints."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.core.constants import InvoiceStatus
from app.core.deps import AdminOrMember, AdminUser, CurrentUser, DbSession
from app.schemas.common import Page
from app.schemas.invoice import (
    InvoiceBulkLookupRequest,
    InvoiceCreateRequest,
    InvoiceRefundRequest,
    InvoiceResponse,
    InvoiceUpdateRequest,
)
from app.services import invoice_service

router = APIRouter(prefix="/api/v1/invoices", tags=["invoices"])


@router.get("", response_model=Page[InvoiceResponse])
async def list_invoices(
    current_user: CurrentUser,
    db: DbSession,
    status_filter: InvoiceStatus | None = Query(default=None, alias="status"),
    vendor_name: str | None = Query(default=None, max_length=255),
    q: str | None = Query(default=None, max_length=255),
    min_amount_cents: int | None = Query(default=None, ge=0),
    max_amount_cents: int | None = Query(default=None, ge=0),
    currency: str | None = Query(default=None, min_length=3, max_length=3),
    sort_by: Literal["created_at", "updated_at", "amount_cents", "status", "vendor_name"] = Query(
        default="created_at"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[InvoiceResponse]:
    """List invoices in the caller's tenant with safe filters and allowlisted sorting."""
    items, total = await invoice_service.list_invoices(
        db,
        tenant_id=current_user.tenant_id,
        status=status_filter.value if status_filter else None,
        vendor_name=vendor_name,
        q=q,
        min_amount_cents=min_amount_cents,
        max_amount_cents=max_amount_cents,
        currency=currency,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[InvoiceResponse.model_validate(inv) for inv in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    payload: InvoiceCreateRequest,
    current_user: AdminOrMember,
    db: DbSession,
) -> InvoiceResponse:
    """Create a new draft invoice."""
    invoice = await invoice_service.create_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        amount_cents=payload.amount_cents,
        currency=payload.currency,
        vendor_name=payload.vendor_name,
        description=payload.description,
        idempotency_key=payload.idempotency_key,
    )
    return InvoiceResponse.model_validate(invoice)


@router.post("/bulk-lookup", response_model=list[InvoiceResponse])
async def bulk_lookup_invoices(
    payload: InvoiceBulkLookupRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> list[InvoiceResponse]:
    """Fetch multiple invoices strictly scoped to the caller's tenant."""
    invoices = await invoice_service.bulk_lookup_invoices(
        db,
        tenant_id=current_user.tenant_id,
        invoice_ids=payload.invoice_ids,
    )
    return [InvoiceResponse.model_validate(inv) for inv in invoices]


@router.get("/{invoice_id}", response_model=InvoiceResponse)
async def get_invoice(
    invoice_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> InvoiceResponse:
    """Get a single invoice by ID within the caller's tenant."""
    invoice = await invoice_service.get_invoice(
        db,
        tenant_id=current_user.tenant_id,
        invoice_id=invoice_id,
    )
    return InvoiceResponse.model_validate(invoice)


@router.patch("/{invoice_id}", response_model=InvoiceResponse)
async def update_invoice(
    invoice_id: UUID,
    payload: InvoiceUpdateRequest,
    current_user: AdminOrMember,
    db: DbSession,
) -> InvoiceResponse:
    """Edit fields on a draft invoice."""
    invoice = await invoice_service.update_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
        amount_cents=payload.amount_cents,
        vendor_name=payload.vendor_name,
        description=payload.description,
    )
    return InvoiceResponse.model_validate(invoice)


@router.delete("/{invoice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_invoice(
    invoice_id: UUID,
    current_user: AdminOrMember,
    db: DbSession,
) -> Response:
    """Soft-delete a non-paid invoice."""
    await invoice_service.soft_delete_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{invoice_id}/submit", response_model=InvoiceResponse)
async def submit_invoice(
    invoice_id: UUID,
    current_user: AdminOrMember,
    db: DbSession,
) -> InvoiceResponse:
    """Submit a draft invoice for admin approval."""
    invoice = await invoice_service.submit_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
    )
    return InvoiceResponse.model_validate(invoice)


@router.post("/{invoice_id}/approve", response_model=InvoiceResponse)
async def approve_invoice(
    invoice_id: UUID,
    current_user: AdminUser,
    db: DbSession,
) -> InvoiceResponse:
    """Approve a submitted invoice (admin only)."""
    invoice = await invoice_service.approve_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
    )
    return InvoiceResponse.model_validate(invoice)


@router.post("/{invoice_id}/pay", response_model=InvoiceResponse)
async def pay_invoice(
    invoice_id: UUID,
    current_user: AdminUser,
    db: DbSession,
) -> InvoiceResponse:
    """Pay an approved invoice from the tenant wallet (admin only)."""
    invoice = await invoice_service.pay_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
    )
    return InvoiceResponse.model_validate(invoice)


@router.post("/{invoice_id}/void", response_model=InvoiceResponse)
async def void_invoice(
    invoice_id: UUID,
    current_user: AdminUser,
    db: DbSession,
) -> InvoiceResponse:
    """Void a draft, submitted, or approved invoice (admin only)."""
    invoice = await invoice_service.void_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
    )
    return InvoiceResponse.model_validate(invoice)


@router.post("/{invoice_id}/refund", response_model=InvoiceResponse)
async def refund_invoice(
    invoice_id: UUID,
    payload: InvoiceRefundRequest,
    current_user: AdminUser,
    db: DbSession,
) -> InvoiceResponse:
    """Refund a paid invoice back to the tenant wallet (admin only)."""
    invoice = await invoice_service.refund_invoice(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        invoice_id=invoice_id,
        reason=payload.reason,
        refund_fee=payload.refund_fee,
    )
    return InvoiceResponse.model_validate(invoice)
