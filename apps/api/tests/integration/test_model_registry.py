"""The model registry (ADR-0030): registering a candidate from a bundle, what each
organization sees, which model scores a communication, and the bundle in the object
store and in the worker's cache."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import BinaryIO

import pytest
from django.db import connection

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.cli.demo import candidate as demo
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.errors import InvalidInputError
from intentguard.core.objects import delete_object, get_object, object_exists, put_object
from intentguard.decisions.services import process_communication
from intentguard.modelregistry import selectors
from intentguard.modelregistry.models import ModelPromotion, ModelVersion
from intentguard.modelregistry.services import (
    ArtifactMismatchError,
    BundleRefusedError,
    ModelVersionTakenError,
    artifact_key,
    candidates,
    fetch_bundle,
    register_candidate,
    resolve_model,
    sync_registry,
    verify_artifact,
)
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from intentguard.scoring import artifacts, bundles, registry
from intentguard.scoring.bundles import BundleError
from support.models import candidate, promoted, write_bundle

pytestmark = pytest.mark.django_db

CALL = "Agent: Calling about the card. Customer: Yes please, send me the details."


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A model cache of the test's own, and no bundle scorer left from another test."""
    folder = tmp_path / "model-cache"
    monkeypatch.setattr(artifacts, "_cache_dir", folder)
    registry.forget_bundle_scorers()
    return folder


@pytest.fixture
def other_owner(db: None) -> Membership:
    user = User.objects.create_user(email="beta-owner@example.com", password=None)
    org = create_organization(name="Beta", slug="beta", owner=user)
    return Membership.objects.select_related("org", "user").get(org=org, user=user)


def _ingest(
    owner: Membership,
    *,
    phone: str = "9000000001",
    model: str | None = None,
    prompt_style: str | None = None,
) -> IngestRequest:
    return IngestRequest(
        text=CALL, product_code="gold-card", phone=phone, model=model, prompt_style=prompt_style
    )


def test_a_candidate_is_registered_with_its_bundle_and_its_event(
    owner: Membership, tmp_path: Path
) -> None:
    path = write_bundle(tmp_path)

    model = register_candidate(
        actor=owner, bundle_path=path, name="acme-tfidf", version="v1", label="Acme TF-IDF"
    )

    data = path.read_bytes()
    assert (model.org_id, model.family, model.kind, model.status) == (
        owner.org_id,
        "tfidf",
        "linear",
        "candidate",
    )
    assert model.artifact_uri == f"models/{owner.org_id}/{model.pk}/bundle.zip"
    assert (model.artifact_sha256, model.artifact_size) == (
        hashlib.sha256(data).hexdigest(),
        len(data),
    )
    assert get_object(model.artifact_uri) == data
    assert model.config["trainer"] == "experiments/demo-candidate/train.py"
    assert (model.prompt_styles, model.created_by_id, model.is_default) == (
        [],
        owner.user_id,
        False,
    )
    assert not ModelPromotion.objects.filter(model_version=model).exists()
    [event] = AuditEvent.objects.filter(action="model.registered")
    assert (event.subject_type, event.subject_id, event.subject_label) == (
        "model_version",
        model.pk,
        "acme-tfidf v1",
    )
    assert event.context == {
        "family": "tfidf",
        "artifact_sha256": model.artifact_sha256,
        "artifact_size": len(data),
    }
    with connection.cursor() as cursor:  # the deferred checks hold for a new candidate
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


@pytest.mark.parametrize(
    ("name", "version", "match"),
    [
        ("baseline", "v1", "built-in model's name"),
        ("zeroshot", "v9", "built-in model's name"),
        ("Acme", "v1", "lowercase letters"),
        ("acme tfidf", "v1", "lowercase letters"),
        ("acme-tfidf", "../v1", "A version is"),
        ("acme-tfidf", "", "A version is"),
    ],
)
def test_a_bad_or_reserved_name_is_refused(
    owner: Membership, tmp_path: Path, name: str, version: str, match: str
) -> None:
    sync_registry()
    with pytest.raises(InvalidInputError, match=match):
        register_candidate(
            actor=owner, bundle_path=write_bundle(tmp_path), name=name, version=version
        )
    assert not ModelVersion.objects.filter(org=owner.org).exists()


def test_a_name_and_version_are_registered_once(owner: Membership, tmp_path: Path) -> None:
    first = candidate(owner, tmp_path)
    with pytest.raises(ModelVersionTakenError):
        candidate(owner, tmp_path)
    assert list(ModelVersion.objects.filter(org=owner.org)) == [first]
    assert AuditEvent.objects.filter(action="model.registered").count() == 1


def test_a_refused_bundle_writes_nothing(owner: Membership, tmp_path: Path) -> None:
    extra = write_bundle(tmp_path, {**demo.members(), "notes.txt": b"hello"})
    with pytest.raises(BundleRefusedError, match="not a member of any bundle"):
        register_candidate(actor=owner, bundle_path=extra, name="acme-tfidf", version="v1")
    onnx = bundles.manifest_bytes(bundles.Manifest(family="onnx_classifier"))
    members = {
        "manifest.json": onnx,
        "model.onnx": b"x",
        "tokenizer.json": b"{}",
        "head.json": b"{}",
    }
    with pytest.raises(BundleRefusedError, match=r"head\.json: holds exactly the keys"):
        register_candidate(
            actor=owner, bundle_path=write_bundle(tmp_path, members), name="acme-onnx", version="v1"
        )
    broken = write_bundle(tmp_path, {**demo.members(), "tfidf.json": b'{"format": "x"}'})
    with pytest.raises(BundleRefusedError, match=r"tfidf\.json"):
        register_candidate(actor=owner, bundle_path=broken, name="acme-tfidf", version="v1")
    assert not ModelVersion.objects.filter(org=owner.org).exists()
    assert not AuditEvent.objects.filter(action="model.registered").exists()


def test_a_failed_registration_leaves_no_bundle_behind(
    owner: Membership, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intentguard.modelregistry.services import candidates

    stored: list[str] = []

    def record_then_fail(**kwargs: object) -> None:
        stored.append(ModelVersion.objects.get(org=owner.org).artifact_uri)
        raise RuntimeError("the audit write failed")

    monkeypatch.setattr(candidates, "record", record_then_fail)
    with pytest.raises(RuntimeError):
        candidate(owner, tmp_path)
    [key] = stored
    assert not object_exists(key)
    assert not ModelVersion.objects.filter(org=owner.org).exists()


@pytest.mark.django_db(transaction=True)
def test_two_registrations_of_one_version_at_once_register_one(
    owner: Membership, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intentguard.modelregistry.services import candidates

    real_save = ModelVersion.save
    both_there = threading.Barrier(2, timeout=10)

    def save_together(model: ModelVersion, *args: object, **kwargs: object) -> None:
        both_there.wait()
        real_save(model, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ModelVersion, "save", save_together)
    assert candidates.TAKEN == "uniq_modelversion_org_name_version"
    outcomes: list[object] = []

    def register(folder: str) -> None:
        try:
            member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
            target = tmp_path / folder
            target.mkdir()
            outcomes.append(candidate(member, target))
        except BaseException as exc:
            outcomes.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=register, args=(name,)) for name in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert sorted(type(o).__name__ for o in outcomes) == ["ModelVersion", "ModelVersionTakenError"]
    assert ModelVersion.objects.filter(org=owner.org).count() == 1
    kept = ModelVersion.objects.get(org=owner.org)
    assert get_object(kept.artifact_uri)  # the winner's bundle; the loser's was removed
    assert AuditEvent.objects.filter(action="model.registered").count() == 1


def test_an_organization_sees_the_built_ins_and_its_own(
    owner: Membership, other_owner: Membership, tmp_path: Path
) -> None:
    sync_registry()
    mine = candidate(owner, tmp_path)
    theirs = candidate(other_owner, tmp_path, name="beta-tfidf")

    # `owned` is the selector's annotation, which the queryset's type does not carry.
    rows = [(m.pk, m.name, m.__dict__["owned"]) for m in selectors.models_visible_to(owner.org)]
    seen = {pk: owned for pk, _, owned in rows}
    assert mine.pk in seen and theirs.pk not in seen
    assert seen[mine.pk] is True
    assert {name for _, name, owned in rows if not owned} == {"baseline", "zeroshot"}
    with pytest.raises(Exception, match="Model not found"):
        selectors.model_or_404(owner.org, theirs.pk)
    with pytest.raises(Exception, match="Model not found"):
        selectors.owned_model_or_404(owner.org, ModelVersion.objects.get(name="baseline").pk)


def test_which_model_scores_a_communication(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """The one the request names, else the one the campaign's current policy names, else
    the default; a candidate is never a model a request may name."""
    sync_registry()
    model = candidate(owner, tmp_path)
    campaign = Campaign.objects.get(product=product, is_default=True)

    by_default = ingest(actor=owner, request=_ingest(owner, phone="9000000001")).communication
    assert by_default.requested_model == "baseline"
    with pytest.raises(InvalidInputError, match="Unknown or inactive model"):
        ingest(actor=owner, request=_ingest(owner, phone="9000000002", model="acme-tfidf"))

    promoted(owner, model)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    by_policy = ingest(actor=owner, request=_ingest(owner, phone="9000000003")).communication
    named = ingest(
        actor=owner, request=_ingest(owner, phone="9000000004", model="baseline")
    ).communication
    assert (by_policy.requested_model, named.requested_model) == ("acme-tfidf", "baseline")

    scored = process_communication(by_policy.pk).assessment
    assert scored is not None and scored.model_version_id == model.pk
    assert scored.evidence.verdict.startswith("TF-IDF + logistic regression")
    baseline_scored = process_communication(named.pk).assessment
    assert baseline_scored is not None and baseline_scored.model_version.name == "baseline"

    add_policy_version_for(actor=owner, campaign=campaign)  # back to the default model
    after = ingest(actor=owner, request=_ingest(owner, phone="9000000005")).communication
    assert after.requested_model == "baseline"


def test_a_prompt_style_is_refused_for_a_model_that_takes_none(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    with pytest.raises(InvalidInputError, match="takes no prompt style"):
        ingest(actor=owner, request=_ingest(owner, prompt_style="direct"))


def test_another_organizations_model_never_resolves_nor_scores(
    owner: Membership, other_owner: Membership, product: Product, tmp_path: Path
) -> None:
    theirs = promoted(other_owner, candidate(other_owner, tmp_path, name="beta-tfidf"))
    assert resolve_model(other_owner.org, "beta-tfidf", None).pk == theirs.pk

    with pytest.raises(InvalidInputError, match="Unknown or inactive model"):
        resolve_model(owner.org, "beta-tfidf", None)
    with pytest.raises(InvalidInputError, match="Unknown or inactive model"):
        ingest(actor=owner, request=_ingest(owner, model="beta-tfidf"))
    campaign = Campaign.objects.get(product=product, is_default=True)
    with pytest.raises(InvalidInputError, match="active model"):
        add_policy_version_for(actor=owner, campaign=campaign, model_version_id=theirs.pk)


def test_the_name_resolves_to_the_organizations_own_version(
    owner: Membership, other_owner: Membership, tmp_path: Path
) -> None:
    """Two organizations may each have `shared-name`: each resolves to its own."""
    mine = promoted(owner, candidate(owner, tmp_path, name="shared-name"))
    theirs = promoted(other_owner, candidate(other_owner, tmp_path, name="shared-name"))
    assert resolve_model(owner.org, "shared-name", None).pk == mine.pk
    assert resolve_model(other_owner.org, "shared-name", None).pk == theirs.pk


# ---- the bundle in the store and in the worker's cache -----------------------------------


def test_the_checksum_of_the_stored_bundle_is_verified(owner: Membership, tmp_path: Path) -> None:
    model = candidate(owner, tmp_path)
    verify_artifact(model)

    put_object(model.artifact_uri, get_object(model.artifact_uri) + b"\0")
    with pytest.raises(ArtifactMismatchError):
        verify_artifact(model)
    put_object(model.artifact_uri, b"")
    with pytest.raises(ArtifactMismatchError):
        verify_artifact(model)


def test_the_worker_downloads_a_bundle_once(
    owner: Membership, tmp_path: Path, _cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = candidate(owner, tmp_path)

    path = fetch_bundle(model)

    assert path == _cache / "bundles" / model.artifact_sha256 / "bundle.zip"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == model.artifact_sha256
    from intentguard.modelregistry.services import artifacts as service

    def no_download(*args: object, **kwargs: object) -> int:
        raise AssertionError("downloaded again")

    monkeypatch.setattr(service, "download_object", no_download)
    assert fetch_bundle(model) == path


def test_a_cache_file_holding_other_bytes_is_replaced(
    owner: Membership, tmp_path: Path, _cache: Path
) -> None:
    model = candidate(owner, tmp_path)
    folder = _cache / "bundles" / model.artifact_sha256
    folder.mkdir(parents=True)
    (folder / "bundle.zip").write_bytes(b"someone else's bytes")

    path = fetch_bundle(model)

    assert hashlib.sha256(path.read_bytes()).hexdigest() == model.artifact_sha256
    assert sorted(p.name for p in folder.iterdir()) == ["bundle.zip"]  # no partial file left


def test_a_link_in_the_cache_is_never_followed(
    owner: Membership, tmp_path: Path, _cache: Path
) -> None:
    model = candidate(owner, tmp_path)
    folder = _cache / "bundles" / model.artifact_sha256
    folder.mkdir(parents=True)
    outside = tmp_path / "outside.zip"
    outside.write_bytes(get_object(model.artifact_uri))  # even the right bytes, behind a link
    (folder / "bundle.zip").symlink_to(outside)

    path = fetch_bundle(model)

    assert not path.is_symlink() and path.read_bytes() == get_object(model.artifact_uri)
    assert outside.read_bytes() == get_object(model.artifact_uri)  # the link's target untouched


def test_a_linked_or_cluttered_cache_folder_is_refused(
    owner: Membership, tmp_path: Path, _cache: Path
) -> None:
    model = candidate(owner, tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (_cache / "bundles").mkdir(parents=True)
    (_cache / "bundles" / model.artifact_sha256).symlink_to(elsewhere)
    with pytest.raises(BundleError, match="folder is not a folder"):
        fetch_bundle(model)
    assert list(elsewhere.iterdir()) == []  # nothing written through the link

    (_cache / "bundles" / model.artifact_sha256).unlink()
    (_cache / "bundles" / model.artifact_sha256 / "bundle.zip").mkdir(parents=True)
    with pytest.raises(BundleError, match="holds a folder"):
        fetch_bundle(model)


def test_a_download_whose_checksum_differs_is_refused_and_dropped(
    owner: Membership, tmp_path: Path, _cache: Path
) -> None:
    model = candidate(owner, tmp_path)
    put_object(model.artifact_uri, bundles.bundle_bytes({**demo.members(), "tfidf.json": b"{}"}))

    with pytest.raises(BundleError, match="SHA-256 differs"):
        fetch_bundle(model)
    folder = _cache / "bundles" / model.artifact_sha256
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("how", ["rewritten in place", "renamed over"])
def test_the_bundle_stored_is_the_one_checked_whatever_happens_to_its_file(
    owner: Membership, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Registration copies the file first and checks, hashes and stores that copy: a
    file changed after the check is never what the store holds."""
    path = write_bundle(tmp_path)
    original = path.read_bytes()
    other = bundles.bundle_bytes(
        {
            **demo.members(),
            "manifest.json": bundles.manifest_bytes(
                bundles.Manifest(family="tfidf", base_model="swapped")
            ),
        }
    )
    real_check = candidates.check_bundle

    def swapped_after_the_check(handle: BinaryIO) -> bundles.Bundle:
        bundle = real_check(handle)
        if how == "rewritten in place":
            path.write_bytes(other)  # the same file: an open handle would read these bytes
        else:
            swap = path.with_name("swap.tmp")
            swap.write_bytes(other)
            swap.replace(path)
        return bundle

    monkeypatch.setattr(candidates, "check_bundle", swapped_after_the_check)

    model = register_candidate(actor=owner, bundle_path=path, name="acme-tfidf", version="v1")

    stored = get_object(artifact_key(model))
    assert stored == original and path.read_bytes() == other
    assert hashlib.sha256(stored).hexdigest() == model.artifact_sha256
    assert model.base_model == ""
    verify_artifact(model)


def test_a_missing_object_fails_the_verification(owner: Membership, tmp_path: Path) -> None:
    model = candidate(owner, tmp_path)
    delete_object(artifact_key(model))
    with pytest.raises(ArtifactMismatchError):
        verify_artifact(model)


def test_no_active_default_model_is_a_422(owner: Membership) -> None:
    """The service never disables the default; a database that has it disabled anyway
    (by hand, with its history row) answers 422 to a request that names no model."""
    sync_registry()
    default = ModelVersion.objects.get(is_default=True)
    ModelPromotion.objects.create(
        org=None,
        model_version=default,
        action="disable",
        from_status="active",
        to_status="disabled",
        actor=None,
        reason="Disabled by hand for this test.",
        evidence_run_ids=[],
    )
    ModelVersion.objects.filter(pk=default.pk).update(status="disabled")

    with pytest.raises(InvalidInputError, match="No default model is active"):
        resolve_model(owner.org, None, None)


def test_a_missing_bundle_fails_the_fetch(owner: Membership, tmp_path: Path) -> None:
    model = candidate(owner, tmp_path)
    delete_object(artifact_key(model))
    with pytest.raises(ArtifactMismatchError):
        fetch_bundle(model)


def test_scoring_loads_the_bundle_once_per_process(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    from intentguard.modelregistry.services import artifacts as service

    fetched: list[str] = []
    real = service.fetch_bundle

    def counting(found: ModelVersion) -> Path:
        fetched.append(found.version)
        return real(found)

    monkeypatch.setattr(service, "fetch_bundle", counting)
    for phone in ("9000000011", "9000000012"):
        communication = ingest(actor=owner, request=_ingest(owner, phone=phone)).communication
        assert process_communication(communication.pk).assessment is not None
    assert fetched == ["v1"]


def test_organizations_are_distinct_owners_of_their_rows(
    owner: Membership, other_owner: Membership, tmp_path: Path
) -> None:
    candidate(owner, tmp_path)
    candidate(other_owner, tmp_path)  # the same name and version: another owner
    assert ModelVersion.objects.filter(name="acme-tfidf", version="v1").count() == 2
    assert {m.org_id for m in ModelVersion.objects.filter(name="acme-tfidf")} == {
        owner.org_id,
        other_owner.org_id,
    }
