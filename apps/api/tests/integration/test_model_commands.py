"""The registry's commands (ADR-0030): `model_import` registers a candidate from a bundle
as the system, `model_status` disables and enables a version as the system, and
`seed_demo --candidate` registers the demo's candidate with the val run that evaluated
it, which is then evidence enough to promote it."""

from __future__ import annotations

import hashlib
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.cli.demo import candidate as demo
from intentguard.communications.models import Communication
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import NewRun, ScorerIdentity, record_run
from intentguard.modelregistry.models import ModelPromotion, ModelVersion
from intentguard.modelregistry.services import promote, sync_registry
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from intentguard.scoring import registry
from support import zipcraft
from support.models import REASON, candidate, promoted, write_bundle
from support.research import register_frozen, rows_for
from support.zipcraft import Entry

pytestmark = pytest.mark.django_db


def _run(*args: str) -> str:
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


def _scored_before_registration(
    owner: Membership, name: str, version: str, *, sha: str | None = None
) -> ExperimentRun:
    """A val run of the organization that scored `name` `version` from its bundle before
    the version was registered: what a trainer records, with the checksum of the bundle
    it scored (the demo's unless `sha` says otherwise)."""
    data = register_frozen()
    sha = hashlib.sha256(demo.bundle_bytes()).hexdigest() if sha is None else sha
    return record_run(
        NewRun(
            name="trained",
            purpose="selection",
            split="val",
            scorer=ScorerIdentity(name, version),
            params=PolicyParams(),
            rows=rows_for(data.version, "val"),
            data=data,
            seed=0,
            duration_ms=5,
            git=None,
            environment={},
            behaviour=registry.bundle_behaviour("tfidf", sha or "0" * 64),
            artifacts={"bundle_sha256": sha} if sha else {},
        ),
        owner=owner.org,
    )


def test_model_import_registers_a_candidate_as_the_system(
    owner: Membership, tmp_path: Path
) -> None:
    path = write_bundle(tmp_path)

    out = _run(
        "model_import", str(path), "--org", owner.org.slug, "--name", "acme-tfidf",
        "--version", "v1", "--label", "Acme",
    )  # fmt: skip

    model = ModelVersion.objects.get(org=owner.org, name="acme-tfidf")
    assert "registered for acme as a candidate" in out and str(model.pk) in out
    assert (model.status, model.created_by_id, model.label, model.metrics) == (
        "candidate",
        None,
        "Acme",
        {},
    )
    [event] = AuditEvent.objects.filter(action="model.registered")
    assert (event.actor_kind, event.actor_display) == ("system", "model_import")


def test_model_import_records_the_metrics_of_the_run_that_scored_the_bundle(
    owner: Membership, tmp_path: Path
) -> None:
    run = _scored_before_registration(owner, "acme-tfidf", "v1")
    _run(
        "model_import", str(write_bundle(tmp_path)), "--org", owner.org.slug,
        "--name", "acme-tfidf", "--version", "v1", "--run", str(run.pk),
    )  # fmt: skip
    metrics = ModelVersion.objects.get(org=owner.org).metrics
    assert metrics["run_id"] == str(run.pk) and metrics["split"] == "val"
    assert metrics["accuracy"] == run.metrics["accuracy"] and "rows" not in metrics


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"--org": "nobody"}, "No organization"),
        ({"bundle": "missing.zip"}, "no such file"),
        ({"--name": "baseline"}, "built-in model's name"),
        ({"--run": "not-a-uuid"}, "no run the organization may read"),
    ],
)
def test_model_import_refuses_what_it_cannot_register(
    owner: Membership, tmp_path: Path, change: dict[str, str], match: str
) -> None:
    sync_registry()
    options = {
        "bundle": str(write_bundle(tmp_path)),
        "--org": owner.org.slug,
        "--name": "acme-tfidf",
        "--version": "v1",
    }
    options.update(change)
    args = [options.pop("bundle")] + [part for pair in options.items() for part in pair]
    with pytest.raises(CommandError, match=match):
        _run("model_import", *args)
    assert not ModelVersion.objects.filter(org=owner.org).exists()


def test_model_import_refuses_a_run_of_another_model(owner: Membership, tmp_path: Path) -> None:
    run = _scored_before_registration(owner, "acme-other", "v1")
    with pytest.raises(CommandError, match="a val run that scored acme-tfidf v1"):
        _run(
            "model_import", str(write_bundle(tmp_path)), "--org", owner.org.slug,
            "--name", "acme-tfidf", "--version", "v1", "--run", str(run.pk),
        )  # fmt: skip


@pytest.mark.parametrize(
    ("sha", "match"),
    [
        ("f" * 64, "scored another bundle"),
        ("", "records no bundle checksum"),
    ],
)
def test_model_import_refuses_a_run_that_scored_other_bytes(
    owner: Membership, tmp_path: Path, sha: str, match: str
) -> None:
    """The figures a version records are the figures of its own bytes: the run's
    `artifacts.bundle_sha256` is the bundle's, or nothing is written."""
    run = _scored_before_registration(owner, "acme-tfidf", "v1", sha=sha)
    with pytest.raises(CommandError, match=match):
        _run(
            "model_import", str(write_bundle(tmp_path)), "--org", owner.org.slug,
            "--name", "acme-tfidf", "--version", "v1", "--run", str(run.pk),
        )  # fmt: skip
    assert not ModelVersion.objects.filter(org=owner.org).exists()


def test_model_import_refuses_a_corrupt_deflate_stream_and_writes_nothing(
    owner: Membership, tmp_path: Path
) -> None:
    entries = [
        Entry(name.encode(), data, method=zipcraft.DEFLATED)
        for name, data in demo.members().items()
    ]
    entries[1].raw_payload = b"\xff" * 32  # tfidf.json: zlib refuses the stream
    path = tmp_path / "corrupt.zip"
    path.write_bytes(zipcraft.build(entries))
    with pytest.raises(CommandError, match=r"tfidf\.json cannot be read"):
        _run(
            "model_import", str(path), "--org", owner.org.slug, "--name", "acme-tfidf",
            "--version", "v1",
        )  # fmt: skip
    assert not ModelVersion.objects.filter(org=owner.org).exists()


def test_model_import_refuses_a_hostile_bundle(owner: Membership, tmp_path: Path) -> None:
    path = write_bundle(tmp_path, {**demo.members(), "../evil.sh": b"rm -rf /"})
    with pytest.raises(CommandError, match="not a member of any bundle"):
        _run(
            "model_import", str(path), "--org", owner.org.slug, "--name", "acme-tfidf",
            "--version", "v1",
        )  # fmt: skip


def test_model_status_disables_and_enables_a_built_in(owner: Membership) -> None:
    sync_registry()
    out = _run("model_status", "disable", "--name", "zeroshot", "--reason", REASON)
    assert "zeroshot" in out and "is disabled" in out
    _run("model_status", "enable", "--name", "zeroshot", "--reason", REASON)

    zeroshot = ModelVersion.objects.get(name="zeroshot")
    assert zeroshot.status == "active"
    history: list[tuple[object, ...]] = list(
        zeroshot.promotions.order_by("created_at").values_list("action", "actor")
    )
    assert history == [
        ("disable", None),
        ("enable", None),
    ]
    assert not AuditEvent.objects.filter(action__startswith="model.").exists()  # the project's


def test_model_status_writes_an_organizations_event_as_the_system(
    owner: Membership, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    _run(
        "model_status", "disable", "--org", owner.org.slug, "--name", "acme-tfidf",
        "--version", "v1", "--reason", REASON,
    )  # fmt: skip
    _run("model_status", "enable", "--id", str(model.pk), "--reason", REASON)

    model.refresh_from_db()
    assert model.status == "candidate"  # promoted again, with its evidence, to decide again
    events = AuditEvent.objects.filter(action__in=["model.disabled", "model.enabled"])
    assert sorted((e.action, e.actor_kind, e.actor_display) for e in events) == [
        ("model.disabled", "system", "model_status"),
        ("model.enabled", "system", "model_status"),
    ]


def test_model_status_refuses_the_default_a_model_in_use_and_a_vague_name(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    sync_registry()
    with pytest.raises(CommandError, match="default model is never disabled"):
        _run("model_status", "disable", "--name", "baseline", "--reason", REASON)
    model = promoted(owner, candidate(owner, tmp_path))
    candidate(owner, tmp_path, version="v2")
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    with pytest.raises(CommandError, match="current policy version uses"):
        _run("model_status", "disable", "--id", str(model.pk), "--reason", REASON)
    with pytest.raises(CommandError, match="2 versions match"):
        _run(
            "model_status", "disable", "--org", owner.org.slug, "--name", "acme-tfidf",
            "--reason", REASON,
        )  # fmt: skip
    with pytest.raises(CommandError, match="No model version"):
        _run("model_status", "enable", "--id", "nope", "--reason", REASON)
    with pytest.raises(CommandError, match="Only a disabled model version"):
        _run("model_status", "enable", "--id", str(model.pk), "--reason", REASON)
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


def test_seed_demo_registers_the_candidate_and_its_evidence(owner: Membership) -> None:
    out = _run(
        "seed_demo", "--org-slug", owner.org.slug, "--candidate", "--no-calls", "--wait", "0"
    )

    model = ModelVersion.objects.get(org=owner.org, name=demo.NAME)
    run = ExperimentRun.objects.get(org=owner.org)
    assert f"candidate: {demo.NAME} {demo.VERSION} registered (candidate)" in out
    assert (model.status, model.created_by_id) == ("candidate", owner.user_id)
    assert (run.registered_model_id, run.split, str(run.pk)) == (
        model.pk,
        "val",
        model.metrics["run_id"],
    )
    assert not Communication.objects.filter(org=owner.org).exists()  # --no-calls

    again = _run(
        "seed_demo", "--org-slug", owner.org.slug, "--candidate", "--no-calls", "--wait", "0"
    )
    assert "already registered" in again and "already here" in again
    assert ModelVersion.objects.filter(org=owner.org).count() == 1

    # The imported run is the evidence a promotion needs.
    result = promote(
        actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk]
    )
    assert result.status == "active"
    assert ModelPromotion.objects.get(model_version=model).evidence_run_ids == [str(run.pk)]


def test_seed_demo_refuses_the_candidate_for_a_second_organization_before_writing(
    owner: Membership,
) -> None:
    """Runs keep their ids, so one organization of a database takes the demo's val run:
    a second is refused before its candidate is registered, never left without its
    evidence."""
    _run("seed_demo", "--org-slug", owner.org.slug, "--candidate", "--no-calls", "--wait", "0")
    user = User.objects.create_user(email="beta-owner@example.com", password=None)
    beta = create_organization(name="Beta", slug="beta", owner=user)

    with pytest.raises(CommandError, match="already in this database for another organization"):
        _run("seed_demo", "--org-slug", "beta", "--candidate", "--no-calls", "--wait", "0")

    assert not ModelVersion.objects.filter(org=beta).exists()
    assert not ExperimentRun.objects.filter(org=beta).exists()


def test_seed_demo_checks_the_calls_model_before_the_candidate(owner: Membership) -> None:
    with pytest.raises(CommandError, match="Unknown or inactive model"):
        _run(
            "seed_demo", "--org-slug", owner.org.slug, "--candidate", "--model", "nope",
            "--wait", "0",
        )  # fmt: skip
    assert not ModelVersion.objects.filter(org=owner.org).exists()
    assert not ExperimentRun.objects.filter(org=owner.org).exists()
