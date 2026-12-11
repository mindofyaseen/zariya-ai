from conftest import SAMPLES
from zariya.canonical import Dataset
from zariya.health import score_clean, score_raw
from zariya.migration import build_plan, execute, plan_hash
from zariya.parsers.excel import parse_tables
from zariya.parsers.whatsapp import migrate_chat
from zariya.adapters.base import ERPAdapter, ErpRef


def dataset():
    ds = parse_tables("al_noor_messy_books.xlsx", (SAMPLES / "al_noor_messy_books.xlsx").read_bytes())
    return migrate_chat("al_noor_whatsapp_chat.txt", (SAMPLES / "al_noor_whatsapp_chat.txt").read_text(encoding="utf-8"), ds, use_llm=False)


def test_parse_and_health():
    ds = dataset()
    assert ds.parties and ds.items and ds.sales
    assert len(ds.xray) > 10  # every fix is explained
    assert score_clean(ds)["score"] > score_raw(ds)["score"]


def test_plan_hash_changes_with_plan():
    ds = dataset()
    p1 = build_plan(ds, ["odoo"])
    p2 = build_plan(ds, ["odoo", "erpnext"])
    assert p1["hash"] == plan_hash(p1) and p1["hash"] != p2["hash"]


class FakeERP(ERPAdapter):
    key = "fake"

    def __init__(self):
        super().__init__({})
        self.calls = []

    def _ref(self, kind, x):
        self.calls.append(kind)
        return ErpRef(self.key, kind, str(len(self.calls)))

    def health(self): return {"ok": True}
    def upsert_party(self, p): return self._ref("party", p)
    def upsert_item(self, i): return self._ref("item", i)
    def create_sale(self, d, party, items, live=False): return self._ref("sale", d)
    def create_purchase(self, d, party, items): return self._ref("purchase", d)
    def record_payment(self, p, party): return self._ref("payment", p)
    def set_stock(self, s, item): return self._ref("stock", s)
    def set_opening(self, o, party): return self._ref("opening", o)


def test_execute_idempotent_with_links():
    ds = dataset(); erp = FakeERP()
    out = execute(ds, erp)
    assert not out["errors"]
    n = erp.calls.count("party")
    assert n == len(ds.parties)
    erp2 = FakeERP()
    execute(ds, erp2, existing_links=out["links"])
    assert erp2.calls.count("party") == 0  # already linked: no duplicate customers
