"""LOG_LEVEL=DEBUG prints nothing that repeats stored or sent values (config/logging.py).

Three loggers write values or credentials at DEBUG. With `settings.DEBUG` on (the dev
settings `just dev-api` and `just dev-worker` run), the debug cursor logs every
statement on `django.db.backends` with its values: a transcript, a phone. The template
engine logs each variable it fails to resolve on `django.template`, with an exception
that repeats the whole context: allauth's password reset mail leaves `username` unset,
and its context holds the recipient and the reset link with its key. `botocore` logs
each request it signs with its headers, the session token of temporary credentials (a
deployment's task role) among them, and `boto3` and `s3transfer` log object keys, an
inbox file's name among them (ADR-0027). `configure_logging` keeps them all at INFO
(`VALUE_LOGGERS`, ADR-0015). Every test runs with the root logger at DEBUG (the
`rendered_logs` fixture sets it) and checks that a DEBUG line was captured before it
checks that no line repeats a value, so none passes on output that left DEBUG out.
"""

import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING, Any

import boto3
import pytest
import structlog
import urllib3
from django.core.files.storage import storages
from django.db import connection, reset_queries
from django.template import engines
from moto import mock_aws
from pydantic import SecretStr
from pytest_django import Settings

from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.config.env import Env
from intentguard.core.objects import STORE, put_object
from intentguard.orgs.models import Membership

if TYPE_CHECKING:
    from conftest import RenderedLogs

log = structlog.get_logger("tests.debug_logging")


def logged(logs: RenderedLogs, logger: str, message: str) -> bool:
    """Whether `logger` logged `message`: the configured formatter names the logger on
    every line it renders, console or JSON."""
    return any(logger in line and message in line for line in logs.lines)


CANARY_PHONE = "+14155550166"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
CANARY_WORD = "canaryquince7731"
TRANSCRIPT = (
    "Customer Name: Asha\nDate of Call: 2026-10-17\n---\n"
    "Agent: Hello Asha, this is about our gold card offer.\n"
    f"Customer: Yes, send me the {CANARY_WORD} details please."
)
CANARY_EMAIL = "canary.debug-recipient@example.org"
CANARY_KEY = "canary-reset-key-5d1f08b3"


@pytest.mark.django_db
def test_statements_are_not_logged_with_their_values_under_debug(
    owner: Membership, product: Product, settings: Settings, rendered_logs: RenderedLogs
) -> None:
    settings.DEBUG = True
    reset_queries()

    ingest(
        actor=owner,
        request=IngestRequest(
            text=TRANSCRIPT, product_code=product.code, phone=CANARY_PHONE, source="ui"
        ),
    )

    # The debug cursor ran and kept each statement with its values (connection.queries
    # reads its queries_log, not the logger, so query-count tests are unaffected) ...
    executed = "\n".join(query["sql"] for query in connection.queries)
    assert CANARY_WORD in executed and CANARY_DIGITS in executed
    # ... a library's DEBUG line from the same ingest was captured (Procrastinate logs
    # this one only at DEBUG; its "Deferred 1 job" is INFO, captured at INFO too) ...
    assert logged(rendered_logs, "procrastinate.jobs", "About to defer 1 job")
    # ... and no line repeats a value.
    assert CANARY_WORD not in rendered_logs.text and CANARY_DIGITS not in rendered_logs.text


def test_a_template_variable_that_fails_to_resolve_is_not_logged_with_the_context(
    rendered_logs: RenderedLogs,
) -> None:
    template = engines["django"].from_string("Hello {{ username }}, reset it at {{ url }}")
    log.debug("rendering_reset_email")  # captured: the root logger is at DEBUG

    body = template.render(
        {"email": CANARY_EMAIL, "url": f"https://app.example/reset/key/{CANARY_KEY}"}
    )

    assert CANARY_KEY in body  # the template was rendered with the context
    assert rendered_logs.named("rendering_reset_email") != []
    assert CANARY_KEY not in rendered_logs.text
    assert CANARY_EMAIL.partition("@")[0] not in rendered_logs.text


CANARY_TOKEN = "canary-session-token-9d4e2b71"
BUCKET = "intentguard-debug-logging"
REGION = "us-east-1"
OBJECT_KEY = "orgs/1/communications/2/raw.txt"
CANARY_NAME = "call-canary-name-58301"  # an inbox file named after its caller


def test_object_store_requests_are_not_logged_with_their_session_token(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    """Temporary credentials sign each request with their session token in its
    X-Amz-Security-Token header, and at DEBUG botocore logs each request's canonical
    form ("botocore.auth") and each prepared request with its headers
    ("botocore.endpoint"). S3 runs in process through moto, which answers a request
    after botocore has signed it."""
    # As tests/integration/test_object_storage.py does: nothing from the shell applies.
    for name in ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)
    monkeypatch.setenv("AWS_SESSION_TOKEN", CANARY_TOKEN)  # the S3 storage signs with it
    sent: list[bytes | None] = []  # a prepared request's header values are bytes

    def record_token(request: Any, **kwargs: object) -> None:
        sent.append(request.headers.get("X-Amz-Security-Token"))

    with mock_aws():
        boto3.client(
            "s3", region_name=REGION, aws_access_key_id="testing", aws_secret_access_key="testing"
        ).create_bucket(Bucket=BUCKET)
        storage = Env(  # every storage field is explicit, so nothing from .env applies
            object_storage="s3",
            s3_bucket=BUCKET,
            s3_endpoint_url=None,
            s3_region=REGION,
            s3_access_key_id="testing",
            s3_secret_access_key=SecretStr("testing"),
        ).object_storage_settings()
        settings.STORAGES = {**settings.STORAGES, STORE: storage}
        s3: Any = storages[STORE]
        s3.connection.meta.client.meta.events.register("before-send.s3", record_token)

        assert put_object(OBJECT_KEY, b"hello", "text/plain") == OBJECT_KEY
        inbox_key = f"inbox/1/{CANARY_NAME}.txt"  # boto3 and s3transfer log keys
        assert put_object(inbox_key, b"hello", "text/plain") == inbox_key
        log.debug("object_store_debug_probe")

    # Every request the storage sent carried the token ...
    assert sent and set(sent) == {CANARY_TOKEN.encode()}
    # ... DEBUG lines were captured ...
    assert logged(rendered_logs, "tests.debug_logging", "object_store_debug_probe")
    # ... and no line repeats the token or an object's key.
    assert CANARY_TOKEN not in rendered_logs.text
    assert CANARY_NAME not in rendered_logs.text


def test_http_request_lines_are_not_logged_with_their_path(rendered_logs: RenderedLogs) -> None:
    """urllib3, which botocore sends through, logs each request's line at DEBUG, and the
    path of an object store's request is the object's key: an inbox file's name (ADR-0027).
    A real request to a local server shows what moto, answering in process, never sends."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format: str, *args: object) -> None:
            return  # the server's own access lines are not what is tested

    server = HTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    try:
        with urllib3.PoolManager() as http:
            url = f"http://127.0.0.1:{server.server_port}/inbox/1/{CANARY_NAME}.txt"
            assert http.request("GET", url).status == 200
        log.debug("http_debug_probe")
    finally:
        server.shutdown()
        server.server_close()

    assert logged(rendered_logs, "tests.debug_logging", "http_debug_probe")
    assert CANARY_NAME not in rendered_logs.text
