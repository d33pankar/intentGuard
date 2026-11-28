"""Which answers may be framed, and by whom (slice 5.4).

Django says `X-Frame-Options: DENY` on everything, with one exception that is Unfold's: it
shows a related object's list or form in a frame of the admin's own origin (the magnifier and
the plus beside a foreign key), and marks those two views `SAMEORIGIN`. The proxy therefore
sets the header only where an upstream gave none (`infra/docker/Caddyfile`, `?`); written
over with DENY, as the other security headers are, those dialogs would stay empty. If Unfold
ever stops framing them, this fails, and the Caddyfile's line can become a plain `>`.
"""

from __future__ import annotations

import pytest
from django.test import Client

from intentguard.accounts.models import User

pytestmark = pytest.mark.django_db


# Unfold's changelist overrides a method with a signature Django 6.1 deprecates; the
# warning is the admin theme's and says nothing about framing.
@pytest.mark.filterwarnings("ignore::django.utils.deprecation.RemovedInDjango2028Warning")
def test_the_admin_frames_its_own_lists_and_forms_and_nothing_else_may_be_framed(
    client: Client,
) -> None:
    staff = User.objects.create_superuser(email="root@example.com", password="correct-horse-1")
    client.force_login(staff)
    users = "/internal/admin/accounts/user/"
    for framed in (users, f"{users}?_popup=1", f"{users}{staff.pk}/change/", f"{users}add/"):
        response = client.get(framed)
        assert response.status_code == 200, framed
        assert response["X-Frame-Options"] == "SAMEORIGIN", framed
    for path in ("/internal/admin/", "/api/v1/health", "/api/v1/csrf"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response["X-Frame-Options"] == "DENY", path
