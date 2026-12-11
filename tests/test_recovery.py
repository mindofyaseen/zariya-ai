"""Udhaar Recovery Agent, Subah ki report and the outbound channel. Fictional data only."""
import pytest

from zariya import briefing, recovery
from zariya.canonical import Dataset, Party, Provenance, SalesDoc
from zariya.channels import channel
from zariya.migration import unique_ids
from zariya.store import Store

T = "demo-test-shop"
P = Provenance("excel", "t.xlsx", "A1", "x", 1.0)


def _credit(pid, name, outstanding, overdue, grade="C", promise_log=None):
    return {"party_id": pid, "party": name, "phone": None, "grade": grade, "score": 40, "outstanding": outstanding,
            "overdue": overdue, "oldest_overdue_days": 50, "reasons": [{"points": -20, "text": "overdue 50 din"}],
            "promise_log": promise_log or [], "promises": {"kept": 0, "broken": len(promise_log or [])}}


INS = {"as_of": "2026-12-10",
       "credit": [_credit("P1", "Bilal Kiryana (fictional)", 50000, 30000, "D"),
                  _credit("P2", "Kashif Store (fictional)", 20000, 8000, "C",
                          [{"status": "broken", "said_on": "2026-12-01", "due": "2026-12-05", "amount": 5000, "raw": "jumma ko"}]),
                  _credit("P3", "Good Payer (fictional)", 4000, 0, "A")],
       "daily": {"2026-12-10": {"sales": 1000, "cash_in": 500, "invoices": 2}},
       "summary": {"findings": {"leakage": 3}, "reconcile": {"leakage_amount": 12000}}}


@pytest.fixture()
def st(tmp_path):
    return Store(local_dir=str(tmp_path))


def test_channel_needs_approval(st):
    with pytest.raises(PermissionError):
        channel().send(st, T, {"name": "x"}, "hi", approval_id="", actor="t")


def test_drafts_approve_reply_followup(st):
    drafts = recovery.generate_drafts(st, T, INS, "Al-Noor Traders", today="2026-12-10")
    kinds = {d["party_id"]: d["kind"] for d in drafts}
    assert kinds == {"P1": "reminder", "P2": "followup"}  # the good payer gets nothing
    assert "Rs 50,000" in next(d for d in drafts if d["party_id"] == "P1")["text"]  # amount from code
    assert recovery.generate_drafts(st, T, INS, "Al-Noor Traders", today="2026-12-10") == []  # no duplicates

    d = next(d for d in drafts if d["party_id"] == "P1")
    r = recovery.decide(st, T, d["id"], "approve", "owner", text="Edited text")
    assert r["status"] == "sent" and r["edited"] and r["text_before"]
    assert st.query(T, "OUTBOX#")[0]["approval_id"] == r["approval_id"]
    with pytest.raises(PermissionError, match="conflict"):
        recovery.decide(st, T, d["id"], "approve", "owner")  # cannot send twice

    r = recovery.record_reply(st, T, d["id"], "jumma ko 19,000 kar dunga", "owner", today="2026-12-10")
    assert r["reply_promise"]["amount"] == 19000 and r["reply_promise"]["due"] == "2026-12-11"
    # promise missed (no payment) -> broken -> follow-up draft a few days later
    later = recovery.generate_drafts(st, T, INS, "Al-Noor Traders", today="2026-12-16")
    assert any(x["party_id"] == "P1" and x["kind"] == "followup" for x in later)
    actions = [a["action"] for a in st.query(T, "AUDIT#", limit=50)]
    assert "recovery.approve" in actions and "message.sent" in actions


def test_morning_report_numbers(st):
    rep = briefing.build(st, T, INS, "Al-Noor Traders")
    assert rep["date"] == "2026-12-11" and rep["numbers"]["sales"] == 1000
    assert "Bilal Kiryana" in rep["text"] and "Leakage: 3" in rep["text"]
    msg = briefing.send(st, T, rep)
    assert msg["kind"] == "morning_report" and st.get(T, "REPORT#latest")["message_id"] == msg["id"]


def test_identical_docs_keep_distinct_ids():
    ds = Dataset()
    p = Party(name="Shop", roles=["customer"], provenance=[P])
    ds.parties[p.id] = p
    for _ in range(2):
        ds.sales.append(SalesDoc(party_id=p.id, date="2026-12-01", lines=[], provenance=[P]))
    assert unique_ids(ds) == 1 and len({s.id for s in ds.sales}) == 2
    assert unique_ids(ds) == 0  # idempotent
