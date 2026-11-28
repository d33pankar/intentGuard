from __future__ import annotations

import uuid

from django.http import HttpRequest
from ninja import Query, Router, Status

from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.customers import selectors, services
from intentguard.customers.schemas import (
    ConflictOut,
    CustomerOut,
    CustomerPage,
    CustomerResolvedOut,
    CustomerResolveIn,
    CustomerUpdateIn,
    IdentifierIn,
    MergeIn,
)
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_membership, current_org

router = Router(tags=["customers"], auth=[session_auth, api_key_auth])
conflicts_router = Router(tags=["customers"], auth=[session_auth, api_key_auth])


@router.get("", response=Envelope[CustomerPage], operation_id="customers_list")
def list_customers(
    request: HttpRequest,
    q: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[CustomerPage]:
    page = paginate(selectors.customers_of(current_org(request), q=q), cursor=cursor, limit=limit)
    return ok(CustomerPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.post(
    "",
    response={200: Envelope[CustomerResolvedOut], 201: Envelope[CustomerResolvedOut]},
    auth=session_auth,
    operation_id="customers_resolve",
    summary="Resolve or create a customer from identifiers",
)
def resolve_customer(
    request: HttpRequest, payload: CustomerResolveIn
) -> Status[Envelope[CustomerResolvedOut]]:
    resolution = services.resolve_customer(
        actor=current_membership(request), **payload.model_dump()
    )
    out = CustomerResolvedOut(status=resolution.status, customer=resolution.customer)  # type: ignore[arg-type]
    return Status(201 if resolution.status == "new" else 200, ok(out))


@router.get("/{mid}", response=Envelope[CustomerOut], operation_id="customers_get")
def get_customer(request: HttpRequest, mid: str) -> Envelope[CustomerOut]:
    return ok(CustomerOut.from_orm(selectors.customer_or_404(current_org(request), mid)))


@router.patch(
    "/{mid}", response=Envelope[CustomerOut], auth=session_auth, operation_id="customers_update"
)
def update_customer(
    request: HttpRequest, mid: str, payload: CustomerUpdateIn
) -> Envelope[CustomerOut]:
    membership = current_membership(request)
    customer = selectors.customer_or_404(membership.org, mid)
    customer = services.update_customer(actor=membership, customer=customer, **payload.model_dump())
    return ok(CustomerOut.from_orm(selectors.customer_or_404(membership.org, customer.mid)))


@router.post(
    "/{mid}/identifiers",
    response={201: Envelope[CustomerOut]},
    auth=session_auth,
    operation_id="customers_add_identifier",
)
def add_identifier(
    request: HttpRequest, mid: str, payload: IdentifierIn
) -> Status[Envelope[CustomerOut]]:
    membership = current_membership(request)
    customer = selectors.customer_or_404(membership.org, mid)
    services.add_identifier(
        actor=membership, customer=customer, kind=payload.kind, value=payload.value
    )
    return Status(201, ok(CustomerOut.from_orm(selectors.customer_or_404(membership.org, mid))))


@router.post(
    "/{mid}/merge",
    response=Envelope[CustomerOut],
    auth=session_auth,
    throttle=[ActorRateThrottle("write")],
    operation_id="customers_merge",
    summary="Merge another customer into this one, after a conflict resolved as the same customer",
    description=(
        "{mid} is the survivor. The conflict must be resolved as `same_customer`, name both "
        "customers and this survivor; neither customer may already be merged. Nothing moves: "
        "the merged customer's rows stay where they are and resolve to the survivor "
        "(ADR-0017). 409 `conflict_not_resolved` or `already_merged`; owners and admins only."
    ),
)
def merge_customer(request: HttpRequest, mid: str, payload: MergeIn) -> Envelope[CustomerOut]:
    survivor = services.merge_customers(
        actor=current_membership(request),
        survivor_mid=mid,
        merged_mid=payload.merged_mid,
        conflict_id=payload.conflict_id,
        note=payload.note,
    )
    return ok(CustomerOut.from_orm(survivor))


@conflicts_router.get(
    "", response=Envelope[list[ConflictOut]], operation_id="identity_conflicts_list"
)
def list_conflicts(
    request: HttpRequest, status: str | None = Query(default="open")
) -> Envelope[list[ConflictOut]]:
    return ok(
        [
            ConflictOut.from_orm(c)
            for c in selectors.conflicts_of(current_org(request), status=status)
        ]
    )


@conflicts_router.get(
    "/{conflict_id}",
    response=Envelope[ConflictOut],
    throttle=[ActorRateThrottle("read")],
    operation_id="identity_conflicts_get",
    summary="One identity conflict: what was submitted, the candidates, its status",
)
def get_conflict(request: HttpRequest, conflict_id: uuid.UUID) -> Envelope[ConflictOut]:
    return ok(ConflictOut.from_orm(selectors.conflict_or_404(current_org(request), conflict_id)))
