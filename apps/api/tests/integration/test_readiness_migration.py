"""`catalog/0012_policy_readiness` and `decisions/0011_decision_review_reason` (slice 4.8)
refuse their reverse while a row says anything but their defaults: dropping the columns
would change when a window was decided, or lose why a version is in review. Over rows
that keep the defaults the reverse goes through (`test_window_migration.py` takes every
4.7 and 4.8 migration back and forward over existing data)."""

from __future__ import annotations

import importlib
from datetime import timedelta

import pytest
from django.apps import apps

from intentguard.catalog.models import Product
from intentguard.catalog.services import add_policy_version
from intentguard.decisions.services import close_windows
from intentguard.orgs.models import Membership
from support.windows import (
    BREAKS,
    CLOCK_START,
    day,
    receive,
    run_last_job,
    script_scores,
    ticking_clock,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db

READINESS = importlib.import_module("intentguard.catalog.migrations.0012_policy_readiness")
REVIEW_CODE = importlib.import_module(
    "intentguard.decisions.migrations.0011_decision_review_reason"
)


def test_the_readiness_columns_stay_while_a_version_sets_them(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    READINESS.refuse_while_used(apps, None)  # the defaults only: it may go

    add_policy_version(campaign=campaign, created_by=owner.user, cutoff_hours=24)

    with pytest.raises(RuntimeError, match="1 policy version"):
        READINESS.refuse_while_used(apps, None)


def test_the_review_code_stays_while_a_version_carries_it(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)
    campaign = windowed_campaign(owner, product)
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 5)))
    REVIEW_CODE.refuse_while_used(apps, None)  # nothing decided yet

    close_windows(now=CLOCK_START + timedelta(hours=73))

    with pytest.raises(RuntimeError, match="1 decision version"):
        REVIEW_CODE.refuse_while_used(apps, None)
