"""Test settings: a real PostgreSQL 18, never SQLite.

The suite connects as the schema owner (ADR-0038): by default the database comes from
OWNER_DATABASE_URL (process environment or the repository `.env`), a CI service container or
the local Compose database, and the owner role creates the test database, owns its tables, and
may disable a table's own triggers and truncate, as two migration tests and the flush do. It
is neither a superuser nor BYPASSRLS, which `tests/conftest.py` checks. Set IG_TEST_DB=container
to start a disposable Postgres with testcontainers instead; the role is made in it.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from intentguard.config.env import env
from intentguard.config.settings.base import *  # noqa: F403

DEBUG = False
STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}  # noqa: F405
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
PROCRASTINATE_READONLY_MODELS = False
# Raw objects go to a throwaway directory, which the first stored object creates
# (private, as mkdtemp would make it) and interpreter exit removes, so nothing a test
# stores outlives the session. Importing these settings creates nothing: mypy loads
# them through django-stubs and ends with os._exit, which runs no atexit handler.
_OBJECTS_DIR = Path(tempfile.gettempdir()) / f"intentguard-objects-{uuid.uuid4().hex}"
atexit.register(shutil.rmtree, _OBJECTS_DIR, ignore_errors=True)
STORAGES["objects"] = {  # noqa: F405
    "BACKEND": "django.core.files.storage.FileSystemStorage",
    "OPTIONS": {
        "location": str(_OBJECTS_DIR),
        "base_url": None,
        "directory_permissions_mode": 0o700,
    },
}

if os.environ.get("IG_TEST_DB") == "container":
    import psycopg
    from psycopg import sql
    from testcontainers.community.postgres import PostgresContainer

    _container = PostgresContainer("postgres:18", driver=None).start()
    _host = _container.get_container_host_ip()
    _port = int(_container.get_exposed_port(5432))
    # The container's user is a superuser, which the suite refuses to run as: make the owner
    # role in it (the attributes `infra/postgres/roles.sql` gives) and the runtime role the
    # suite's second connection uses, and connect as the owner.
    _owner_password = "intentguard_owner"  # noqa: S105 - a throwaway container
    _app = env.database_settings(role="runtime")
    with psycopg.connect(
        host=_host,
        port=_port,
        dbname=_container.dbname,
        user=_container.username,
        password=_container.password,
        autocommit=True,
    ) as _admin:
        _admin.execute(
            sql.SQL("CREATE ROLE intentguard_owner LOGIN CREATEDB PASSWORD {}").format(
                sql.Literal(_owner_password)
            )
        )
        _admin.execute(
            sql.SQL("CREATE ROLE intentguard_app LOGIN PASSWORD {}").format(
                sql.Literal(str(_app["PASSWORD"]))
            )
        )
    DATABASES["default"].update(  # noqa: F405
        {
            "NAME": _container.dbname,
            "USER": "intentguard_owner",
            "PASSWORD": _owner_password,
            "HOST": _host,
            "PORT": _port,
        }
    )
else:
    # The suite's role (ADR-0038): the owner, which the test database belongs to.
    DATABASES["default"] = env.database_settings(role="owner")  # noqa: F405

# A session found holding another scope than its thread's fails the statement instead of being
# repaired (ADR-0039), in the suite and in the worker subprocess it starts. This is not a scope:
# these settings define none, so that worker starts with no scope, as a deployed one does.
TENANCY_FAIL_OUT_OF_STEP = True

# Modules of `tests/` whose tasks a worker subprocess of the suite also loads
# (`tests/support/subprocess_worker.py` sets the variable for the tenancy tests' probes).
PROCRASTINATE_IMPORT_PATHS = [
    name for name in os.environ.get("IG_TEST_TASK_MODULES", "").split(",") if name
]

# High enough that no test meets a limit it does not set itself (override_settings).
THROTTLE_RATES = {"read": "10000/min", "write": "10000/min", "export": "10000/min"}
