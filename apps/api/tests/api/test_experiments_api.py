"""The research endpoints (ADR-0028): runs, datasets and dataset versions, read-only,
session only, for `research.manage`. Payloads carry ids, labels, scores and hashes,
never a text. The isolation cases are in `test_org_isolation.py`."""

from __future__ import annotations

import json
import uuid
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key
from support.research import FROZEN, entry, make_checkout, register_frozen, small_run

pytestmark = pytest.mark.django_db

PINNED = {
    "manifest.json": "845a5ac8ec6fb782bf82bd25ccc228881e1d16f9818d7a5bdef61adeec6255d8",
    "wts_benchmark.jsonl": "9577ba052d8119766582c2cd17dec38ced5d49cd49e2d91edaf4f7c11cb4d2b6",
}


@pytest.fixture
def research() -> dict[str, str]:
    """The registered benchmark and a run of `manage.py eval --save` over its val split."""
    call_command("eval", "--split", "val", "--models", "baseline", "--save", stdout=StringIO())
    run = ExperimentRun.objects.get()
    assert run.data_version is not None
    return {
        "run": str(run.pk),
        "dataset": str(run.data_version.dataset_id),
        "version": str(run.data_version_id),
    }


def _urls(ids: dict[str, str]) -> list[str]:
    return [
        "/api/v1/experiments/runs",
        f"/api/v1/experiments/runs/{ids['run']}",
        "/api/v1/experiments/hypotheses",
        "/api/v1/datasets",
        f"/api/v1/datasets/{ids['dataset']}/versions",
        f"/api/v1/datasets/versions/{ids['version']}",
    ]


def _client_for(org: Organization, role: str) -> Client:
    user = User.objects.create_user(email=f"{role}@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _data(client: Client, url: str) -> Any:
    response = client.get(url)
    assert response.status_code == 200, (url, response.content)
    return response.json()["data"]


@pytest.mark.parametrize(
    ("role", "status"),
    [
        (Role.ADMIN, 200),
        (Role.RESEARCHER, 200),
        (Role.ANALYST, 403),
        (Role.REVIEWER, 403),
    ],
)
def test_research_manage_reads_the_registry(
    org: Organization, research: dict[str, str], role: str, status: int
) -> None:
    client = _client_for(org, role)

    for url in _urls(research):
        assert client.get(url).status_code == status, url


def test_api_keys_and_anonymous_callers_are_refused(
    owner: Membership, owner_client: Client, research: dict[str, str]
) -> None:
    secret = create_api_key(actor=owner, name="crm", scopes=[]).secret
    key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")

    for url in _urls(research):
        assert owner_client.get(url).status_code == 200, url
        assert key_client.get(url).status_code == 401, url
        assert Client().get(url).status_code == 401, url


def test_no_payload_holds_a_text(owner_client: Client, research: dict[str, str]) -> None:
    lines = (FROZEN / "wts_benchmark.jsonl").read_text().splitlines()
    texts = [json.loads(line)["text"] for line in lines if line.strip()]
    bodies = [owner_client.get(url).content.decode() for url in _urls(research)]

    assert all(texts) and len(bodies) == 6
    leaked = [text[:20] for text in texts for body in bodies if text in body]
    assert leaked == []
    # The customer turns alone are not there either (the scorer's input).
    assert not any("Customer:" in body for body in bodies)


def test_the_hypotheses_carry_their_verdicts_figures_and_runs(owner_client: Client) -> None:
    """The committed summaries, as the Experiments page reads them: per dataset version
    the tally and each verdict with its interval, `n` and runs. The figures are held to
    the run exports by `test_thesis_numbers_index.py`."""
    items = _data(owner_client, "/api/v1/experiments/hypotheses")["items"]

    assert [item["id"] for item in items] == ["H1", "H2", "H3"]
    for item in items:
        assert item["protocol"].startswith("experiments/h") and item["metric"]
        assert item["analyses"], item["id"]
        for analysis in item["analyses"]:
            results = analysis["results"]
            tally = (analysis["supported"], analysis["not_supported"], analysis["inconclusive"])
            assert sum(tally) == len(results) > 0
            for result in results:
                assert result["verdict"] in {"supported", "not supported", "inconclusive"}
                assert result["low"] <= result["estimate"] <= result["high"]
                assert result["n"] > 0 and result["runs"]
                for run in result["runs"]:
                    uuid.UUID(run["id"])
                    assert run["purpose"] in {"final", "reproduction", "selection"}
    # A verdict on a provisional dataset version says so: the data is model-written.
    by_dataset = {
        (item["id"], analysis["dataset"]): analysis["provisional"]
        for item in items
        for analysis in item["analyses"]
    }
    assert by_dataset[("H1", "wts-synthetic")] is False
    assert by_dataset[("H1", "wts-calls")] is True
    assert by_dataset[("H3", "wts-multichannel")] is True


def test_a_run_shows_its_provenance_figures_and_rows(
    owner_client: Client, research: dict[str, str]
) -> None:
    run = _data(owner_client, f"/api/v1/experiments/runs/{research['run']}")

    assert (run["kind"], run["purpose"], run["split"], run["is_project"]) == (
        "eval",
        "selection",
        "val",
        True,
    )
    assert run["data_version"] == {
        "id": research["version"],
        "dataset_name": "wts-synthetic",
        "version": 1,
        "content_sha256": run["data_sha256"],
        "provisional": False,
    }
    assert run["registered_model"]["name"] == "baseline" and run["config_path"] == ""
    assert (run["n"], run["accuracy"], run["macro_f1"]) == (17, 0.824, 0.798)
    assert run["metrics"]["intervals"]["accuracy"]["n"] == 17
    assert run["environment"]["device"] == "cpu"
    assert len(run["rows"]) == 17
    assert set(run["rows"][0]) == {
        "id",
        "scenario",
        "style",
        "expected",
        "predicted",
        "score",
        "guard",
    }


def test_each_run_counts_its_owners_looks_at_the_test_split(
    owner_client: Client, research: dict[str, str], tmp_path: Path
) -> None:
    """A final run and a reproduction are two looks at the test split of the same
    version: every run on that version shows both, so a report can cite the count."""
    checkout = make_checkout(tmp_path)
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    with override_settings(REPO_ROOT=checkout.root):
        for _ in range(2):
            call_command("run_experiment", str(config), "--final", stdout=StringIO())

    items = _data(owner_client, "/api/v1/experiments/runs")["items"]
    assert {item["purpose"] for item in items} == {"selection", "final", "reproduction"}
    assert {item["test_looks"] for item in items} == {2}
    assert _data(owner_client, f"/api/v1/experiments/runs/{research['run']}")["test_looks"] == 2


def test_the_run_list_filters_and_pages(owner_client: Client, research: dict[str, str]) -> None:
    data = register_frozen()
    small_run(data, name="second")
    url = "/api/v1/experiments/runs"

    newest = _data(owner_client, f"{url}?limit=1")
    assert [item["name"] for item in newest["items"]] == ["second"] and newest["next_cursor"]
    older = _data(owner_client, f"{url}?limit=1&cursor={newest['next_cursor']}")
    assert [item["id"] for item in older["items"]] == [research["run"]]
    assert older["next_cursor"] is None
    for query, names in (
        ("name=benchmark", ["benchmark"]),
        ("model=baseline", ["second", "benchmark"]),
        ("split=val&kind=eval&purpose=selection", ["second", "benchmark"]),
        ("purpose=final", []),
        ("model=zeroshot", []),
    ):
        assert [item["name"] for item in _data(owner_client, f"{url}?{query}")["items"]] == names
    assert owner_client.get(f"{url}?purpose=first").status_code == 422
    assert "rows" not in newest["items"][0] and "metrics" not in newest["items"][0]


def test_a_dataset_version_shows_its_manifest_counts_and_checksums(
    owner_client: Client, research: dict[str, str]
) -> None:
    (dataset,) = _data(owner_client, "/api/v1/datasets")["items"]
    (listed,) = _data(owner_client, f"/api/v1/datasets/{research['dataset']}/versions")["items"]
    version = _data(owner_client, f"/api/v1/datasets/versions/{research['version']}")

    assert (dataset["name"], dataset["task"], dataset["is_project"]) == (
        "wts-synthetic",
        "intent",
        True,
    )
    assert dataset["label_rule"] == "wts-label-rule-1"
    assert listed["id"] == version["id"] == research["version"]
    assert (version["version"], version["item_count"], version["source_path"]) == (
        1,
        62,
        "datasets/synthetic",
    )
    assert version["file_checksums"] == PINNED
    assert version["counts"]["split"] == {"test": 23, "train": 22, "val": 17}
    assert version["manifest"]["seed"] == 42 and version["manifest"]["counts"] == version["counts"]


def test_rows_that_do_not_exist_are_not_found(owner_client: Client) -> None:
    missing = uuid.uuid4()

    for url in (
        f"/api/v1/experiments/runs/{missing}",
        f"/api/v1/datasets/{missing}/versions",
        f"/api/v1/datasets/versions/{missing}",
    ):
        response = owner_client.get(url)
        assert response.status_code == 404, url
        assert response.json()["error"]["code"] == "not_found"


def test_a_threshold_run_shows_its_choices_and_is_listed_for_its_model(
    owner_client: Client,
) -> None:
    """The policy form's "Fill from a run" (ADR-0033): `experiment_runs_list` by kind and
    model, and the run's `threshold` block typed in `experiment_runs_get`."""
    from intentguard.modelregistry.services import sync_registry
    from intentguard.scoring.thresholds import identity
    from support.thresholds import threshold_run

    sync_registry()
    baseline = ModelVersion.objects.owned_by(None).get(name="baseline")
    run = threshold_run(baseline)

    listed = owner_client.get(
        f"/api/v1/experiments/runs?kind=threshold&model_version_id={baseline.pk}"
    ).json()["data"]["items"]
    assert [item["id"] for item in listed] == [str(run.pk)]
    detail = owner_client.get(f"/api/v1/experiments/runs/{run.pk}").json()["data"]
    block = detail["threshold"]
    raw = detail["metrics"]["threshold"]
    assert [identity(c) for c in block["choices"]] == [identity(c) for c in raw["choices"]]
    assert [c["figures"]["false_stop"] for c in block["choices"]] == [
        c["figures"]["false_stop"] for c in raw["choices"]
    ]
    assert (block["stage"], block["score_kind"], block["source_run_id"]) == (
        "selection",
        "raw",
        run.metrics["threshold"]["source_run_id"],
    )
    first = block["choices"][0]
    assert set(first) >= {"policy", "cost_ratio", "costs", "objective", "threshold", "figures"}
    assert set(first["figures"]["loss"]) >= {"estimate", "low", "high", "n", "seed"}
    eval_run = owner_client.get(f"/api/v1/experiments/runs/{block['source_run_id']}").json()
    assert eval_run["data"]["threshold"] is None
