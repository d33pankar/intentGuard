"""The /api/v1 NinjaAPI instance: routers, auth defaults, error handling."""

from __future__ import annotations

from ninja import NinjaAPI

from intentguard.api.handlers import register_exception_handlers
from intentguard.catalog.api import campaigns_router, products_router
from intentguard.communications.api import (
    backfills_router,
    batches_router,
    inbox_router,
    llm_credentials_router,
    model_backfills_router,
)
from intentguard.contacts.api import router as contacts_router
from intentguard.core.api import router as system_router
from intentguard.core.auth import session_auth
from intentguard.customers.api import conflicts_router
from intentguard.customers.api import router as customers_router
from intentguard.dashboard.api import router as dashboard_router
from intentguard.dashboard.api import status_router as customer_status_router
from intentguard.datasets.api import datasets_router, tasks_router
from intentguard.datasets.api import router as labeled_examples_router
from intentguard.decisions.api import communications_router, decisions_router
from intentguard.experiments.api import comparison_router
from intentguard.experiments.api import router as experiments_router
from intentguard.exports.api import router as exports_router
from intentguard.modelregistry.api import router as models_router
from intentguard.orgs.api import invitations_router, me_router, orgs_router
from intentguard.orgs.auth import api_key_auth
from intentguard.reviews.api import router as reviews_router

api = NinjaAPI(
    title="IntentGuard API",
    version="1",
    description="Customer disengagement detection and When-To-Stop decisions.",
    urls_namespace="api-v1",
    auth=[session_auth, api_key_auth],
    docs_url="/docs",
    openapi_url="/openapi.json",
)
register_exception_handlers(api)
api.add_router("/", system_router)
api.add_router("/me", me_router)
api.add_router("/orgs", orgs_router)
api.add_router("/orgs/current/inbox", inbox_router)  # the communications slice's (ADR-0027)
# The communications slice's, which records each credential's calls (ADR-0036).
api.add_router("/orgs/current/llm-credentials", llm_credentials_router)
api.add_router("/invitations", invitations_router)
api.add_router("/products", products_router)
api.add_router("/campaigns", campaigns_router)
api.add_router("/customers", customers_router)
api.add_router("/identity-conflicts", conflicts_router)
api.add_router("/communications", communications_router)
api.add_router("/batches", batches_router)
api.add_router("/contact-attempts", contacts_router)
api.add_router("/decisions", decisions_router)
api.add_router("/models", models_router)
api.add_router("/models", comparison_router)  # the experiments slice's (ADR-0032)
# The communications slice's, which writes what a backfill scores (ADR-0036, slice 4.11).
api.add_router("/models", model_backfills_router)
api.add_router("/backfills", backfills_router)
api.add_router("/dashboard", dashboard_router)
api.add_router("/customer-status", customer_status_router)
api.add_router("/labeled-examples", labeled_examples_router)
api.add_router("/datasets", datasets_router)
api.add_router("/annotation-tasks", tasks_router)
api.add_router("/experiments", experiments_router)
api.add_router("/reviews", reviews_router)
api.add_router("/exports", exports_router)
