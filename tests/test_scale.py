"""Scale path: per-client chats, entity resolution with blocking, reconciliation, credit score, cut-over,
resumable execution. Uses the fictional 500-client sample set and its answer key."""
import json
import time
from pathlib import Path

import pytest

from zariya import credit
from zariya.adapters.base import ErpRef
from zariya.canonical import Dataset, Party, Provenance
from zariya.cleaning.resolver import Resolver
from zariya.migration import apply_cutover, build_plan, execute, plan_preview
from zariya.parsers.client_chat import counterpart_from_filename, migrate_client_chats, promise_due, read_zip
from zariya.parsers.excel import parse_tables
from zariya.reconcile import reconcile

BASE = Path(__file__).resolve().parents[1] / "sample_data" / "al_noor_full_500"
P = Provenance("excel", "t.xlsx", "A1", "x", 1.0)


@pytest.fixture(scope="module")
def full():
    if not BASE.exists():
        pytest.skip("run scripts/make_scale_data.py --clients 500")
    ds = Dataset()
    t = time.time()
    parse_tables("al_noor_clients.xlsx", (BASE / "al_noor_clients.xlsx").read_bytes(), ds)
    parse_tables("al_noor_orders.xlsx", (BASE / "al_noor_orders.xlsx").read_bytes(), ds)
    migrate_client_chats(read_zip((BASE / "al_noor_whatsapp_chats.zip").read_bytes()), ds, use_llm=False)
    rec = reconcile(ds)
    return ds, rec, json.loads((BASE / "answer_key.json").read_text()), time.time() - t


def test_ingest_is_fast_and_resolves_every_client(full):
    ds, _, key, secs = full
    assert secs < 30
    customers = [p for p in ds.parties.values() if "customer" in p.roles]
    assert len(customers) == 500  # 515 rows incl. 15 planted duplicates, + chat contacts by name variant / phone
    assert ds.stats["read_by_rules"] > 2500


def test_reconcile_matches_answer_key(full):
    ds, rec, key, _ = full
    assert rec["leakage"] == len(key["leakage"])
    assert rec["leakage_amount"] == pytest.approx(sum(x["amount"] for x in key["leakage"]))
    assert abs(rec["mismatch"] - len(key["mismatch"])) <= 5
    assert abs(rec["payment_not_in_books"] - len(key["payments_missing_in_books"])) <= 5
    f = next(f for f in ds.findings if f["kind"] == "leakage")
    assert f["proofs"] and f["proofs"][0]["source"] == "whatsapp"


def test_credit_scores_are_explained(full):
    ds, *_ = full
    scores = credit.score_customers(ds)
    assert scores and all(0 <= s["score"] <= 100 and s["grade"] in "ABCD" for s in scores)
    worst = scores[0]
    assert worst["overdue"] > 0 and worst["reasons"]
    assert any(s["promises"]["broken"] for s in scores)


def test_cutover_folds_history_and_holds_proposals(full):
    ds0, *_ = full
    ds = Dataset.from_dict(ds0.to_dict())
    owed_before = sum(o.amount for o in ds.openings) + sum(s.total - s.paid for s in ds.sales if not any(
        f.startswith("only_in_") for f in s.flags)) - sum(p.amount for p in ds.payments if p.direction == "in" and not any(
        f.startswith("only_in_") for f in p.flags))
    cut = apply_cutover(ds, "2026-12-01")
    assert all(s.date >= "2026-12-01" for s in ds.sales)
    assert cut["folded_sales"] > 0 and cut["proposals_held"] > 0
    owed_after = sum(o.amount for o in ds.openings) + sum(s.total - s.paid for s in ds.sales) - sum(
        p.amount for p in ds.payments if p.direction == "in")
    # same total udhaar, minus customer advances that are not written as opening udhaar
    assert owed_after >= owed_before - 1
    plan = build_plan(ds, ["odoo"], cut)
    pv = plan_preview(plan, per_op=5)
    assert pv["ops_truncated"] and len(pv["ops"]) <= 5 * len(plan["counts"]) and pv["hash"] == plan["hash"]


def test_resolver_rules():
    ds = Dataset()
    r = Resolver.for_ds(ds)
    a = r.party("Nasir Hamdani Kiryana Store", P, phone="03001234567")
    b = r.party("Mansoor Hamdani Store", P, phone="03007654321")
    assert r.party("Nasir Hamdani (Kemari)", P).id == a.id  # area in brackets ignored, given name decides
    assert r.party("+92 300 7654321", P).id == b.id  # unsaved contact matched by phone
    c = r.party("Danish Rana Medical & General", P)
    assert r.party("Danish Tareen Medical & General", P).id != c.id  # family name differs
    s = r.item("Surf Excel 1kg", P, uom="ctn", price=8640)
    r.item("Sufi Banaspati 1kg", P, uom="ctn", price=6300)
    assert r.item("Surf 1kg", P, uom="ctn", price=8640).id == s.id
    assert r.item("Cheeni 50kg", P, uom="bori", price=7400).id == r.item("Sugar 50kg", P, uom="bori", price=7400).id


def test_client_chat_helpers():
    assert counterpart_from_filename("WhatsApp Chat with Bilal Store.txt") == "Bilal Store"
    assert promise_due("2026-12-09", "Friday ko de dunga") == "2026-12-11"  # 9 Dec 2026 is a Wednesday
    assert promise_due("2026-12-09", "kal pakka") == "2026-12-10"


class _FakeErp:
    key = "fake"

    def __init__(self, fail_after=None):
        self.n, self.fail_after = 0, fail_after

    def supports(self, op):
        return True

    def _ref(self, model, i):
        self.n += 1
        return ErpRef("fake", model, str(i))

    def upsert_party(self, p):
        return self._ref("party", p.id)

    def upsert_item(self, i):
        return self._ref("item", i.id)

    def set_opening(self, o, r):
        return self._ref("opening", o.party_id)

    def set_stock(self, s, r):
        return self._ref("stock", s.item_id)

    def create_sale(self, s, pr, irs, live=False):
        return self._ref("sale", s.id)

    def record_payment(self, m, r):
        return self._ref("pay", m.id)


def test_execute_is_resumable_and_parallel():
    ds = Dataset()
    for i in range(60):
        p = Party(name=f"Shop {i}", roles=["customer"], provenance=[P])
        ds.parties[p.id] = p
    erp = _FakeErp()
    first = execute(ds, lambda: erp, threads=4, deadline=time.time() - 1)  # deadline already passed: nothing written
    assert not first["done"] and first["summary"]["ok"] == 0
    half = execute(ds, erp, existing_links={k: v for k, v in list(execute(ds, _FakeErp())["links"].items())[:30]})
    assert half["done"] and half["summary"]["ok"] == 30  # the other 30 were already linked, so skipped
    saved = []
    full = execute(ds, lambda: _FakeErp(), threads=4, checkpoint=saved.append, checkpoint_every=10)
    assert full["summary"]["ok"] == 60 and len(saved) == 6
