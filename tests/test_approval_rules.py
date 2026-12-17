import pytest
from src.auditra.approval.store import AUTO, PENDING, RuleError, check_decision, classify


def res(decision="APPROVE", payable=1000.0, adjustments=None, needs_human=False,
        concerns=None, agreed=True, findings=None, final_decision=None, final_payable=None):
    return {
        "invoice_id": "INV-T",
        "final": {
            "decision": final_decision or decision,
            "payable_amount": payable if final_payable is None else final_payable,
            "needs_human": needs_human, "summary": "s", "adjustments": adjustments or [],
        },
        "guard": {"agreed": agreed, "issues": []},
        "validator": {"engine_decision": decision, "payable_amount": payable,
                      "findings": findings or [], "concerns": concerns or []},
        "engine_findings": [x["code"] for x in (findings or [])],
    }


def test_clean_approve_is_auto():
    assert classify(res())["status"] == AUTO


def test_adjust_is_pending():
    r = res("ADJUST", 900.0, adjustments=[{"code": "E1"}], findings=[{"code": "E1"}])
    assert classify(r)["status"] == PENDING


def test_reject_is_pending():
    assert classify(res("REJECT", 0.0, findings=[{"code": "E8"}]))["status"] == PENDING


@pytest.mark.parametrize("kw", [
    {"needs_human": True},
    {"concerns": ["odd"]},
    {"agreed": False},
    {"final_decision": "ADJUST"},
    {"final_payable": 999.0},
])
def test_any_flag_makes_clean_approve_pending(kw):
    assert classify(res(**kw))["status"] == PENDING


def test_pending_has_reasons_and_auto_has_none():
    assert classify(res(needs_human=True))["reasons"]
    assert classify(res())["reasons"] == []


def test_approve_allowed_on_pending_adjust():
    check_decision(PENDING, "ADJUST", "APPROVE", "rev", None)


def test_engine_reject_cannot_be_approved():
    with pytest.raises(RuleError):
        check_decision(PENDING, "REJECT", "APPROVE", "rev", "x")


def test_engine_reject_can_be_confirmed_without_note():
    check_decision(PENDING, "REJECT", "REJECT", "rev", None)


@pytest.mark.parametrize("note", [None, "", "   "])
def test_reject_payable_needs_note(note):
    with pytest.raises(RuleError):
        check_decision(PENDING, "ADJUST", "REJECT", "rev", note)


def test_reject_payable_with_note_ok():
    check_decision(PENDING, "APPROVE", "REJECT", "rev", "wrong vendor")


@pytest.mark.parametrize("status", ["AUTO_APPROVED", "APPROVED", "REJECTED"])
def test_decided_is_final(status):
    with pytest.raises(RuleError):
        check_decision(status, "ADJUST", "APPROVE", "rev", "x")


def test_bad_action_and_blank_actor():
    with pytest.raises(RuleError):
        check_decision(PENDING, "ADJUST", "EDIT", "rev", "x")
    with pytest.raises(RuleError):
        check_decision(PENDING, "ADJUST", "APPROVE", "  ", "x")