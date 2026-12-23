from dataclasses import replace

import pytest

from agent import Evidence, run, validate
from evaluate import evaluate
from fixtures import AS_OF, CASES, USER, select


@pytest.mark.parametrize("question,ids,expected", CASES)
def test_cases(question, ids, expected):
    result = run(question, select(ids), AS_OF, USER)
    assert {k: v.get("value") for k, v in result["profile"].items()} == expected


def test_forged_evidence():
    m = select("bill")[0]
    e = Evidence("bill", m["date"], "card_suffix", "0042", 2, "Card ending in 0042")
    assert validate(e, m)
    assert not validate(replace(e, value="1234"), m)
    assert not validate(replace(e, line=1), m)
    assert not validate(replace(e, quote="invented"), m)


def test_no_duplicate_evidence():
    with pytest.raises(ValueError):
        run("vehicle", select("v") * 2, AS_OF, USER)


def test_zero_unsupported_claims():
    assert evaluate()["unsupported"] == 0


def test_planner_sees_only_question():
    from unittest.mock import Mock

    from google.genai import types

    from planner import propose

    client = Mock()
    response = client.models.generate_content.return_value
    response.function_calls = [
        types.FunctionCall(name="vehicle"),
        types.FunctionCall(name="vehicle"),
    ]
    assert propose("my car", client) == ["vehicle"]
    request = client.models.generate_content.call_args.kwargs
    assert request["contents"] == "my car"
    assert request["config"].automatic_function_calling.disable
    for call in [
        types.FunctionCall(name="send"),
        types.FunctionCall(name="city", args={"other": "address"}),
    ]:
        response.function_calls = [call]
        with pytest.raises(ValueError):
            propose("my city", client)


def test_tool_scope():
    data = run("profile", select("v bill"), AS_OF, USER, selected=["vehicle"])
    assert list(data["profile"]) == ["vehicle"]
    with pytest.raises(ValueError):
        run("profile", [], AS_OF, USER, selected=["mail"])


def test_tie_on_city():
    one = select("city")[0]
    other = {**one, "id": "updated", "body": "City: Westvale"}
    assert (
        run("city", [one, other], AS_OF, USER)["profile"]["city"]["status"]
        == "conflict"
    )
