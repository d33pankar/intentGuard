"""Where a tenancy scope wider than one organization is entered (ADR-0039): the whole list.

`system` scope sees every organization's rows and `auth` scope the identity tables of every
organization, so each place that names one is listed here with its reason, as
`test_guard_reach.py` holds the guards. A new site fails this file until it is listed,
which is the moment to ask whether an organization's scope would do. So does a management
command that opts into system scope, and a request's scope entered anywhere but the two
places that learn a request's organization.

What the scan reads is every **reference**, not every call: the name under whatever it was
imported as, an attribute of that name on anything, and the name as a string (`getattr`),
each placed in the innermost function that holds it, or `<module>`. So an alias
(`from ... import system_scope as wide`, `wide = tenancy.system_scope`) and a call at import
time are seen. What makes a scope from parts (`Scope`, `_entered`, the `_scope` variable)
is `core/tenancy.py`'s alone: no other module imports or names it.

What it does not close: an organization's scope (`org_scope`, any code may enter one, and
`test_periodic_scopes.py` holds the periodic work to its own), and what runs inside a listed
block, which is that function's review."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest
from django.core.management import get_commands, load_command_class

from intentguard.core import tenancy
from intentguard.core.command_scope import TenancyScoped

REPO = Path(__file__).resolve().parents[4]
SRC = REPO / "apps" / "api" / "src" / "intentguard"
COMMANDS = SRC / "cli" / "management" / "commands"

# (file under src/intentguard, enclosing function) -> why every organization's rows.
SYSTEM_SCOPE = {
    ("core/task_scope.py", "entity_scope"): (
        "a job for one entity reads which organization the entity belongs to, once"
    ),
    ("core/command_scope.py", "execute"): (
        "a management command that declares tenancy_scope = 'system' (the list below)"
    ),
    ("orgs/middleware.py", "request_scope"): (
        "the admin: a signed-in staff user under /internal/admin/, never the user alone"
    ),
    ("orgs/services/__init__.py", "create_organization"): (
        "no organization exists yet to scope the writes to, and the slug check reads all"
    ),
    ("communications/services/sweep.py", "sweep_batches"): (
        "selects the batches to complete or expire; each is handled in its organization"
    ),
    ("communications/services/retention.py", "purge_expired"): (
        "selects the organizations with a window or a parked object; each is purged in its own"
    ),
    ("communications/services/recovery.py", "retry_failed_scoring"): (
        "the operator's retry selects the failed communications; each chunk is its organization's"
    ),
    ("communications/services/discovery.py", "queue_discovery"): (
        "selects the organizations whose inbox is on; each scan is its organization's job"
    ),
    ("communications/services/batch_poll.py", "poll"): (
        "selects the backfills with a batch at a provider; each is polled in its organization"
    ),
    ("decisions/services/closing.py", "close_windows"): (
        "selects the due windows; each is decided in its organization"
    ),
    ("decisions/services/closing.py", "retry_unguarded"): (
        "selects the communications whose guard could not run; each is retried in its own"
    ),
    ("decisions/services/closing.py", "adopt_unscored"): (
        "selects the unscored communications nothing would decide; each is adopted in its own"
    ),
}

# The lookups that find the organization before any scope can be entered: read-only.
AUTH_SCOPE = {
    ("orgs/selectors.py", "memberships_for_user"): (
        "the middleware's lookup and /me list a user's memberships in every organization"
    ),
    ("orgs/selectors.py", "membership_for"): (
        "a switch of organization, or one just created, is not the request's"
    ),
    ("orgs/selectors.py", "api_key_by_prefix"): "the key says whose request this is",
    ("orgs/selectors.py", "invitation_by_token"): (
        "the token says which organization invites; the locked read is the organization's"
    ),
}

# A request's scope, entered where its organization becomes known and left by the boundary.
REQUEST_SCOPE = {
    ("orgs/middleware.py", "__call__"): "request_boundary",
    ("orgs/auth.py", "authenticate"): "enter_request_org",
}

# The commands that run in system scope, and why each needs every organization's rows.
SYSTEM_COMMANDS = {
    "migrate": "data migrations read and write tenant rows of every organization",
    "bootstrap": "creates the first user, organization and memberships",
    "seed_demo": "seeds an organization's demo data and registers the project's candidate",
    "purge_expired": "the retention purge, across organizations (it works per organization)",
    "discover_inbox": "reads every enabled inbox (each in its organization's scope)",
    "retry_failed_scoring": "an operator's retry across organizations (per organization)",
    "rotate_credentials": "reseals every organization's provider credentials",
    "dataset_export": "research: writes a dataset version's files from annotations",
    "dataset_register": "research: registers the project's dataset versions",
    "dataset_verify": "research: re-hashes every registered dataset folder",
    "eval": "research: scores the project's benchmark",
    "export_runs": "research: writes the project's run exports",
    "import_runs": "research: imports run exports, ids kept",
    "model_import": "the registry: registers a candidate, the project's or an organization's",
    "model_status": "the registry: disables or enables a version, as the system",
    "reproduce": "research: repeats the committed final runs",
    "run_experiment": "research: records runs and calibrations",
    "sync_models": "the registry: upserts the built-in versions, the project's rows",
    "train": "research: trains on a dataset version and registers the candidate",
}
# Commands of ours that say nothing, and so start with no scope: above all the worker,
# whose context every job's thread copies.
NO_SCOPE_COMMANDS = {"scoring_worker", "llm_stub", "check_database_role", "export_openapi"}


TENANCY = "intentguard.core.tenancy"
WIDE = frozenset({"system_scope", "auth_scope"})
REQUEST = frozenset({"request_boundary", "enter_request_org"})
# What makes or enters a scope from parts, and where the current one is kept: the tenancy
# module's alone. With these a scope could be entered that no list here names.
PRIVATE = frozenset({"Scope", "_entered", "_scope", "_organization", "_apply"})
GUARDED = WIDE | REQUEST | PRIVATE
MODULE = "<module>"
IMPORT = "<import>"


class _References(ast.NodeVisitor):
    """Every reference to a guarded name of `core/tenancy.py` in one module, as
    (innermost function or `<module>`, the tenancy name)."""

    def __init__(self) -> None:
        self.found: list[tuple[str, str]] = []
        self._names: dict[str, str] = {}  # a local name -> the tenancy name it was imported as
        self._modules: set[str] = set()  # the local names bound to the tenancy module
        self._within = [MODULE]

    # ---- what the module imported ----

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            local = alias.asname or alias.name
            if node.module == TENANCY:
                if alias.name == "*":
                    self.found.append((IMPORT, "*"))
                elif alias.name in PRIVATE:
                    self.found.append((IMPORT, alias.name))
                self._names[local] = alias.name
            elif f"{node.module}.{alias.name}" == TENANCY:
                self._modules.add(local)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == TENANCY and alias.asname:
                self._modules.add(alias.asname)

    # ---- where a name is used ----

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # Decorators, defaults and annotations are evaluated where the function is defined.
        for outside in (*node.decorator_list, node.args, node.returns):
            if outside is not None:
                self.visit(outside)
        self._within.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self._within.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._function(node)

    def visit_Name(self, node: ast.Name) -> None:
        name = self._names.get(node.id)
        if name in GUARDED:
            self.found.append((self._within[-1], name))

    def visit_Attribute(self, node: ast.Attribute) -> None:
        base = node.value
        of_tenancy = (isinstance(base, ast.Name) and base.id in self._modules) or (
            isinstance(base, ast.Attribute) and base.attr == "tenancy"
        )
        if node.attr in WIDE | REQUEST or (node.attr in PRIVATE and of_tenancy):
            self.found.append((self._within[-1], node.attr))
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and node.value in GUARDED - {"Scope"}:
            self.found.append((self._within[-1], node.value))


def _references(source: str) -> list[tuple[str, str]]:
    visitor = _References()
    visitor.visit(ast.parse(source))
    return visitor.found


def _files() -> Iterator[Path]:
    """Live code, migrations included: `core/tenancy.py` defines the names, so it is the one
    module the scan does not read."""
    for path in sorted(SRC.rglob("*.py")):
        if path != SRC / "core" / "tenancy.py":
            yield path


def _sites(names: frozenset[str]) -> dict[tuple[str, str], set[str]]:
    """Every reference to one of `names` in live code, by file and innermost function."""
    found: dict[tuple[str, str], set[str]] = {}
    for path in _files():
        for within, name in _references(path.read_text(encoding="utf-8")):
            if name in names:
                found.setdefault((str(path.relative_to(SRC)), within), set()).add(name)
    return found


def test_system_scope_is_entered_only_where_this_file_lists() -> None:
    entered = set(_sites(frozenset({"system_scope"})))
    assert entered == set(SYSTEM_SCOPE), sorted(entered ^ set(SYSTEM_SCOPE))
    assert all(reason.strip() for reason in SYSTEM_SCOPE.values())


def test_auth_scope_is_entered_only_by_the_lookups_that_find_the_organization() -> None:
    entered = set(_sites(frozenset({"auth_scope"})))
    assert entered == set(AUTH_SCOPE), sorted(entered ^ set(AUTH_SCOPE))


def test_a_requests_scope_is_entered_only_by_the_middleware_and_the_key() -> None:
    found = _sites(REQUEST)
    assert {key: next(iter(names)) for key, names in found.items()} == REQUEST_SCOPE


def test_what_makes_a_scope_from_parts_is_the_tenancy_modules_alone() -> None:
    """Nothing reaches around the context managers: no other module imports or names the
    scope variable, the class that makes a scope, or the function that enters any scope it
    is handed, and none imports the module's names wholesale."""
    assert _sites(PRIVATE | {"*"}) == {}
    # Text, too: a name the parser's view would not tie to the module.
    for path in _files():
        text = path.read_text(encoding="utf-8")
        assert "tenancy._" not in text and "import _scope" not in text, path


# A reference the scan must see, each a way around a list that read calls of the bare name
# inside function bodies only.
SEEN = {
    "an import under another name": (
        "from intentguard.core.tenancy import system_scope as wide\n"
        "def unit():\n    with wide('x'):\n        pass\n",
        [("unit", "system_scope")],
    ),
    "a second name for it at import time": (
        "from intentguard.core import tenancy as t\nwide = t.system_scope\n",
        [(MODULE, "system_scope")],
    ),
    "a call at import time": (
        "from intentguard.core.tenancy import system_scope\nEVERY = system_scope('x')\n",
        [(MODULE, "system_scope")],
    ),
    "a decorator, evaluated where the function is defined": (
        "from intentguard.core.tenancy import auth_scope\n@auth_scope()\ndef lookup():\n    pass\n",
        [(MODULE, "auth_scope")],
    ),
    "the name as a string": (
        "from intentguard.core import tenancy\n"
        "def unit():\n    return getattr(tenancy, 'system_scope')('x')\n",
        [("unit", "system_scope")],
    ),
    "a scope made from parts": (
        "from intentguard.core import tenancy\n"
        "def unit():\n    return tenancy._entered(tenancy.Scope(kind='system'))\n",
        [("unit", "_entered"), ("unit", "Scope")],
    ),
    "the parts, imported": (
        "from intentguard.core.tenancy import Scope, _entered as enter\n"
        "def unit():\n    return enter(Scope(kind='system'))\n",
        [(IMPORT, "Scope"), (IMPORT, "_entered"), ("unit", "_entered"), ("unit", "Scope")],
    ),
    "the variable, through the dotted module": (
        "import intentguard.core.tenancy\n"
        "def unit(scope):\n    intentguard.core.tenancy._scope.set(scope)\n",
        [("unit", "_scope")],
    ),
    "the module under another name": (
        "import intentguard.core.tenancy as t\ndef unit(scope):\n    t._scope.set(scope)\n",
        [("unit", "_scope")],
    ),
    "everything, wholesale": ("from intentguard.core.tenancy import *\n", [(IMPORT, "*")]),
    "a request's scope, in a nested function": (
        "from intentguard.core.tenancy import enter_request_org\n"
        "def outer():\n    def inner(org):\n        return enter_request_org(org)\n",
        [("inner", "enter_request_org")],
    ),
}
# Not a reference: another module's class of the same name, and an organization's scope.
UNSEEN = (
    "from intentguard.experiments.selectors import Scope\n"
    "from intentguard.core.tenancy import org_scope, no_scope, current_scope, NO_SCOPE\n"
    "def unit(org):\n    with org_scope(org):\n        return Scope(), current_scope()\n"
)


@pytest.mark.parametrize("case", SEEN)
def test_the_scan_sees_a_scope_however_it_is_named(case: str) -> None:
    source, expected = SEEN[case]
    assert _references(source) == expected


def test_the_scan_leaves_an_organizations_scope_and_other_modules_names_alone() -> None:
    assert _references(UNSEEN) == []


def _declared(name: str) -> str:
    command = load_command_class("intentguard.cli", name)
    assert isinstance(command, TenancyScoped), f"{name} does not take its scope from its class"
    return command.tenancy_scope


def test_the_commands_that_run_in_system_scope_are_these() -> None:
    ours = {path.stem for path in COMMANDS.glob("*.py") if path.stem != "__init__"}
    assert ours == set(SYSTEM_COMMANDS) | NO_SCOPE_COMMANDS
    assert {name for name in ours if _declared(name) == tenancy.SYSTEM} == set(SYSTEM_COMMANDS)
    assert {name for name in ours if _declared(name) == tenancy.NONE} == NO_SCOPE_COMMANDS


def test_migrate_is_ours_and_every_other_command_keeps_no_scope() -> None:
    """Django's own commands, and the installed apps', say nothing: `shell`, `dbshell`,
    `procrastinate` (the worker the failure-injection tests start) run with no scope."""
    commands = get_commands()
    assert commands["migrate"] == "intentguard.cli"
    for name in ("shell", "procrastinate", "createsuperuser", "showmigrations"):
        command = load_command_class(commands[name], name)
        assert not isinstance(command, TenancyScoped), name


def test_no_setting_and_no_environment_variable_names_a_scope() -> None:
    """The default is none in every process: the settings modules and the environment's
    schema hold nothing a scope could be read from (`TENANCY_FAIL_OUT_OF_STEP` says how a
    difference is met, not which scope)."""
    settings_dir = SRC / "config" / "settings"
    for path in [*sorted(settings_dir.glob("*.py")), SRC / "config" / "env.py"]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        assert not names & {"system_scope", "org_scope", "auth_scope", "enter_request_org"}, path
        assigned = {
            target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        assert {name for name in assigned if "TENANCY" in name.upper()} <= {
            "TENANCY_FAIL_OUT_OF_STEP"
        }, path
