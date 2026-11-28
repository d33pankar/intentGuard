"""`decisions_pendingwindow` (ADR-0035, slice 4.8): a windowed campaign's window that
waits, with no version, for more channels than it holds, or whose communications all
failed or were skipped. One row per effective customer, campaign and window, written and
deleted only under the effective customer's lock, which every writer of the pair's
decisions takes: the pending state lives here, never on another communication's row, so
no writer updates a row another job holds and the lock order stays the scoring job's.
The `close_windows` sweep reads the rows past `cutoff_at` through `ix_pendingwindow_cutoff`
and decides each window with what it has.

The table is mutable state, not history: it holds ids and times only, and a row is
deleted in the transaction that writes its window's first version. Reversed, the table
is dropped: its windows then wait for nothing and are decided by their next assessment,
as before the slice."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    # The campaign, customer and organization tables are this app's ancestors already
    # (`0005`); depending on a later catalog migration would tie the registry slice's
    # migrations, which a test takes back alone, to this one.
    dependencies = [("decisions", "0009_contested_and_rolling_rank")]

    operations = [
        migrations.CreateModel(
            name="PendingWindow",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("window_id", models.CharField(max_length=32)),
                ("window_start", models.DateTimeField()),
                ("window_end", models.DateTimeField()),
                ("cutoff_at", models.DateTimeField()),
                (
                    "campaign",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="pending_windows",
                        to="catalog.campaign",
                    ),
                ),
                (
                    "customer",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="pending_windows",
                        to="customers.customer",
                    ),
                ),
                (
                    "org",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="%(class)s_set",
                        to="orgs.organization",
                    ),
                ),
            ],
            options={"ordering": ["cutoff_at"]},
        ),
        migrations.AddIndex(
            model_name="pendingwindow",
            index=models.Index(fields=["cutoff_at", "id"], name="ix_pendingwindow_cutoff"),
        ),
        migrations.AddConstraint(
            model_name="pendingwindow",
            constraint=models.UniqueConstraint(
                fields=("customer", "campaign", "window_id"),
                name="uniq_pendingwindow_customer_campaign_window",
            ),
        ),
        migrations.AddConstraint(
            model_name="pendingwindow",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("window_id", "default"), _negated=True),
                    ("window_start__lte", models.F("window_end")),
                ),
                name="ck_pendingwindow_window",
            ),
        ),
    ]
