from intentguard.core.envelope import Envelope, FieldErrorOut, fail, ok


def test_ok_wraps_data_with_success_true() -> None:
    env = ok({"a": 1})
    assert env.success is True
    assert env.data == {"a": 1}
    assert env.error is None


def test_fail_carries_problem_and_fields() -> None:
    env = fail(
        "validation_error",
        "Validation failed",
        "bad",
        [FieldErrorOut(field="x", message="required")],
    )
    assert env.success is False
    assert env.data is None
    assert env.error is not None
    assert env.error.code == "validation_error"
    assert env.error.fields[0].field == "x"
    assert set(env.model_dump()) == {"success", "data", "error", "meta"}


def test_envelope_is_generic() -> None:
    schema = Envelope[int].model_json_schema()
    assert schema["properties"]["data"]["anyOf"][0] == {"type": "integer"}
