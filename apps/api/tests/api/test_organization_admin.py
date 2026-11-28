"""The organization admin never writes back what a service owns.

`mid_sequence` is the last customer number `customers.services.allocate_mid` handed out,
and memberships change only through `orgs.services`: `change_member_role` and
`remove_member` count the owners under the organization's row lock, and
`accept_invitation` creates memberships. The change page posted the counter and every
member's role as they were when it loaded, and saving wrote every column: a save while
customers were being created moved the counter back, so every new customer of that
organization then failed on `uniq_customer_org_mid` (a 500) until someone repaired the
counter by hand, and a save after a demotion made through the API undid it. The counter
is read-only, an existing organization saves only the fields staff changed on the page
(compared with the values it loaded, so a setting changed through the API meanwhile is
kept), and memberships are read-only (in the inline and in their own admin).

Organizations are neither added nor deleted here: `create_organization` writes the
owner's membership with the organization, and its audit events keep it (PROTECT).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import TYPE_CHECKING

import pytest
from django.http import HttpRequest
from django.test import Client
from django.urls import reverse

from intentguard.accounts.models import User
from intentguard.customers.services import allocate_mid, resolve_customer
from intentguard.orgs.admin import OrganizationAdmin
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import (
    change_member_role,
    update_organization,
)

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff_client(db: None) -> Client:
    """A superuser's session; what a request raises is raised in the test."""
    staff = User.objects.create_superuser(email="staff@example.com", password=None)
    client = Client()
    client.force_login(staff)
    return client


def change_url(org: Organization) -> str:
    return reverse("admin:orgs_organization_change", args=[org.pk])


@dataclass
class _Select:
    name: str
    multiple: bool
    options: list[tuple[str, bool]] = field(default_factory=list)  # (value, selected)

    def submitted(self) -> list[str]:
        chosen = [value for value, selected in self.options if selected]
        if self.multiple:
            return chosen
        return chosen[:1] or [value for value, _ in self.options[:1]]


class _BrowserForm(HTMLParser):
    """What a browser submits from the page's form `form_id` when nothing is edited: each
    named input, select and textarea in it that is not disabled, a checkbox or radio only
    when checked, a select's selected option (its first when none is). Buttons are left
    out (a test names the one it clicks), and so is what a <template> holds."""

    def __init__(self, form_id: str) -> None:
        super().__init__(convert_charrefs=True)
        self.form_id = form_id
        self.fields: dict[str, list[str]] = {}
        self._in_form = False
        self._templates = 0
        self._select: _Select | None = None
        self._textarea: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "form" and found.get("id") == self.form_id:
            self._in_form = True
        elif tag == "template":
            self._templates += 1
        if not self._in_form or self._templates or "disabled" in found:
            return
        name = found.get("name")
        if tag == "option" and self._select is not None:
            self._select.options.append((found.get("value") or "", "selected" in found))
        elif tag == "input" and name:
            self._input(name, (found.get("type") or "text").lower(), found)
        elif tag == "select" and name:
            self._select = _Select(name, multiple="multiple" in found)
        elif tag == "textarea" and name:
            self._textarea = (name, [])

    def _input(self, name: str, kind: str, found: dict[str, str | None]) -> None:
        if kind in {"submit", "button", "image", "reset", "file"}:
            return
        if kind in {"checkbox", "radio"}:
            if "checked" in found:
                value = found.get("value")
                self._add(name, "on" if value is None else value)
            return
        self._add(name, found.get("value") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "template" and self._templates:
            self._templates -= 1
        elif tag == "form":
            self._in_form = False
        elif tag == "select" and self._select is not None:
            for value in self._select.submitted():
                self._add(self._select.name, value)
            self._select = None
        elif tag == "textarea" and self._textarea is not None:
            name, parts = self._textarea
            text = "".join(parts)  # a browser drops one newline right after <textarea>
            self._add(
                name,
                text.removeprefix("\r\n") if text.startswith("\r") else text.removeprefix("\n"),
            )
            self._textarea = None

    def handle_data(self, data: str) -> None:
        if self._textarea is not None:
            self._textarea[1].append(data)

    def _add(self, name: str, value: str) -> None:
        self.fields[name] = [*self.fields.get(name, []), value]


def form_as_loaded(html: str, form_id: str = "organization_form") -> dict[str, list[str]]:
    """The fields a browser posts back from the page's form if nothing is edited."""
    parser = _BrowserForm(form_id)
    parser.feed(html)
    parser.close()
    assert parser.fields, f"the page has no form {form_id!r}"
    return parser.fields


# ---- the customer counter ---------------------------------------------------------------


def test_a_page_loaded_before_new_customers_leaves_their_numbers_allocated(
    staff_client: Client, org: Organization, owner: Membership
) -> None:
    """Two customers were created while the page was open. Saving it, renamed, keeps the
    counter where they left it, so the next customer gets the next MID rather than one
    already taken: an IntegrityError on uniq_customer_org_mid, a 500 for every new
    customer of the organization until someone repaired the counter by hand."""
    resolve_customer(actor=owner, phone="+91 90000 00001")
    url = change_url(org)
    loaded = form_as_loaded(staff_client.get(url).content.decode())  # mid_sequence 1
    resolve_customer(actor=owner, phone="+91 90000 00002")
    resolve_customer(actor=owner, phone="+91 90000 00003")

    res = staff_client.post(url, {**loaded, "name": "Acme Renamed", "_save": ""})

    assert res.status_code == 302, res.content.decode()[:2000]
    newest = resolve_customer(actor=owner, phone="+91 90000 00004").customer
    assert newest.mid == "MID-000004"
    org.refresh_from_db()
    assert (org.name, org.mid_sequence) == ("Acme Renamed", 4)


@pytest.mark.django_db(transaction=True)
def test_a_number_allocated_while_the_page_is_saved_stays_allocated(
    staff_client: Client, org: Organization, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    """A MID allocated, and committed, after the admin read the organization and before
    it saved is kept. Showing the counter read-only is not enough on its own: saving
    every column wrote back the counter as the admin had read it."""
    url = change_url(org)
    loaded = form_as_loaded(staff_client.get(url).content.decode())
    read = OrganizationAdmin.get_object
    allocated: list[object] = []

    def read_then_allocate(
        self: OrganizationAdmin, request: HttpRequest, object_id: str, from_field: str | None = None
    ) -> Organization | None:
        found: Organization | None = read(self, request, object_id, from_field)
        if request.method == "POST":  # on a thread, connection and transaction of its own
            allocated.extend(race.run(lambda: allocate_mid(org)))
        return found

    monkeypatch.setattr(OrganizationAdmin, "get_object", read_then_allocate)

    res = staff_client.post(url, {**loaded, "name": "Acme Renamed", "_save": ""})

    assert res.status_code == 302, res.content.decode()[:2000]
    assert allocated == ["MID-000001"]
    org.refresh_from_db()
    assert (org.name, org.mid_sequence) == ("Acme Renamed", 1)


def test_saving_the_page_unchanged_writes_nothing(staff_client: Client, org: Organization) -> None:
    before = Organization.objects.filter(pk=org.pk).values().get()
    url = change_url(org)
    loaded = form_as_loaded(staff_client.get(url).content.decode())

    res = staff_client.post(url, {**loaded, "_save": ""})

    assert res.status_code == 302, res.content.decode()[:2000]
    assert Organization.objects.filter(pk=org.pk).values().get() == before  # updated_at too


def test_a_page_loaded_before_a_settings_change_leaves_the_new_settings(
    staff_client: Client, org: Organization, owner: Membership
) -> None:
    """The owner set a retention window, a region and the strict policy through the API
    while the page was open. Saving the page, renamed, keeps them: the form compares
    each field with the value the page loaded, not with the row as read again at save
    time, which counted every old value the page posted as a change and wrote it back."""
    url = change_url(org)
    loaded = form_as_loaded(staff_client.get(url).content.decode())
    assert loaded["initial-retention_days"] == ["90"]  # what it loaded: the 2.8 default
    update_organization(
        membership=owner, retention_days=30, default_region="US", validation_policy="strict"
    )

    res = staff_client.post(url, {**loaded, "name": "Acme Renamed", "_save": ""})

    assert res.status_code == 302, res.content.decode()[:2000]
    saved = Organization.objects.values(
        "name", "retention_days", "default_region", "validation_policy"
    ).get(pk=org.pk)
    assert saved == {
        "name": "Acme Renamed",
        "retention_days": 30,
        "default_region": "US",
        "validation_policy": "strict",
    }


def test_organizations_are_neither_added_nor_deleted_here(
    staff_client: Client, org: Organization
) -> None:
    """An organization added here would have no owner, and its audit events keep one
    from being deleted (`PROTECT`, ADR-0016)."""
    assert staff_client.get(reverse("admin:orgs_organization_add")).status_code == 403
    delete = reverse("admin:orgs_organization_delete", args=[org.pk])
    assert staff_client.get(delete).status_code == 403
    assert staff_client.post(delete, {"post": "yes"}).status_code == 403
    assert Organization.objects.filter(pk=org.pk).exists()


# ---- memberships on the organization's page ---------------------------------------------


def test_the_organization_page_shows_the_counter_and_memberships_read_only(
    staff_client: Client, org: Organization, analyst: Membership
) -> None:
    Organization.objects.filter(pk=org.pk).update(mid_sequence=7351)

    page = staff_client.get(change_url(org))

    assert page.status_code == 200
    html = page.content.decode()
    assert "mid_sequence" in page.context["adminform"].readonly_fields
    assert "Mid sequence" in html and "7351" in html  # shown,
    assert 'name="mid_sequence"' not in html  # never as an input
    [inline] = page.context["inline_admin_formsets"]
    assert inline.formset.model is Membership
    assert len(inline.formset.initial_forms) == 2
    assert inline.has_view_permission
    assert not inline.has_add_permission
    assert not inline.has_change_permission
    assert not inline.has_delete_permission
    assert analyst.user.email in html  # each member is shown,
    for index in (0, 1):  # a role never as an input
        assert f'name="memberships-{index}-role"' not in html
        assert f'name="memberships-{index}-DELETE"' not in html


def test_a_page_loaded_before_a_demotion_leaves_the_new_role(
    staff_client: Client, org: Organization, owner: Membership
) -> None:
    """An admin demoted to analyst through the API while the page was open stays an
    analyst when the page is saved, even though the POST carries the old role (the page
    posted every member's role, as it had loaded them)."""
    demoted = Membership.objects.create(
        org=org, user=User.objects.create_user(email="admin@example.com"), role=Role.ADMIN
    )
    url = change_url(org)
    page = staff_client.get(url)
    loaded = form_as_loaded(page.content.decode())
    [inline] = page.context["inline_admin_formsets"]
    index = [form.instance.pk for form in inline.formset.initial_forms].index(demoted.pk)
    change_member_role(actor=owner, membership_id=demoted.pk, role=Role.ANALYST)

    res = staff_client.post(url, {**loaded, f"memberships-{index}-role": "admin", "_save": ""})

    assert res.status_code == 302, res.content.decode()[:2000]
    assert Membership.objects.get(pk=demoted.pk).role == Role.ANALYST


# ---- the membership admin ---------------------------------------------------------------


def test_the_membership_admin_shows_a_membership_and_never_changes_it(
    staff_client: Client, analyst: Membership
) -> None:
    url = reverse("admin:orgs_membership_change", args=[analyst.pk])

    page = staff_client.get(url)

    assert page.status_code == 200
    assert 'name="role"' not in page.content.decode()
    form = {"org": str(analyst.org_id), "user": str(analyst.user_id), "role": "owner"}
    assert staff_client.post(url, {**form, "_save": ""}).status_code == 403
    assert Membership.objects.get(pk=analyst.pk).role == Role.ANALYST


def test_the_membership_admin_neither_adds_nor_deletes(
    staff_client: Client, org: Organization, analyst: Membership
) -> None:
    newcomer = User.objects.create_user(email="newcomer@example.com")
    add = reverse("admin:orgs_membership_add")
    delete = reverse("admin:orgs_membership_delete", args=[analyst.pk])

    assert staff_client.get(add).status_code == 403
    form = {"org": str(org.pk), "user": str(newcomer.pk), "role": "owner", "_save": ""}
    assert staff_client.post(add, form).status_code == 403
    assert staff_client.get(delete).status_code == 403
    assert staff_client.post(delete, {"post": "yes"}).status_code == 403
    assert Membership.objects.filter(pk=analyst.pk).exists()
    assert not Membership.objects.filter(user=newcomer).exists()
