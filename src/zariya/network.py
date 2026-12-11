"""Zariya Network: two businesses on Zariya (e.g. a distributor and a retailer who buys from it) link their
books with both owners' consent. Each side's sales/purchases/payments *with the other* are matched
automatically, and every disagreement shows up on both screens with both proofs.

Privacy: only documents between the two linked businesses are compared and shown; nothing about either
side's other customers or suppliers is shared. Either owner can revoke the link at any time.

Conflict handling:
  - one link per pair of businesses (deterministic id, created with a conditional write);
  - each side writes only its OWN decision record (NETDEC#<link>#<item>#<side>), so the two owners can
    never overwrite each other; the item's state is computed from both:
        both "agree" (or one agrees with the other's "mine_is_right")  -> resolved
        both "mine_is_right"                                           -> disputed (talk to each other)
        one side decided, the other not yet                            -> waiting
  - a resolution that means "my books are missing this document" creates a normal pending proposal in that
    business: it still needs that owner's approval before anything reaches their ERP.
"""
from __future__ import annotations

import hashlib
import time
from collections import defaultdict
from datetime import date

from . import platform
from .books import full_books
from .canonical import Dataset
from .cleaning.normalize import name_similarity
from .store import Store

PLATFORM = platform.PLATFORM
DATE_WINDOW = 3
AMOUNT_TOL = 0.01


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def link_id(t1: str, t2: str) -> str:
    a, b = sorted([t1, t2])
    return "L-" + hashlib.sha1(f"{a}|{b}".encode()).hexdigest()[:10]


def _side(link: dict, tenant: str) -> str:
    if tenant == link["a"]:
        return "a"
    if tenant == link["b"]:
        return "b"
    raise PermissionError("this business is not part of the link")


def get_link(st: Store, lid: str, tenant: str) -> dict:
    link = st.get(PLATFORM, f"LINK#{lid}")
    if not link:
        raise ValueError("link not found")
    _side(link, tenant)
    return link


def my_links(st: Store, tenant: str) -> list[dict]:
    out = []
    for ptr in st.query(tenant, "NETLINK#", limit=200):
        link = st.get(PLATFORM, f"LINK#{ptr['id']}")
        if link:
            side = _side(link, tenant)
            peer = link["b" if side == "a" else "a"]
            out.append(link | {"me": side, "peer": peer, "peer_name": link[f"{'b' if side == 'a' else 'a'}_name"],
                               "my_party_name": link.get(f"{side}_party"), "waiting_for_me": link["status"] == "requested" and side == "b"})
    return out


def request_link(st: Store, tenant: str, peer_code: str, my_party_name: str, actor: str) -> dict:
    """A (e.g. the distributor) asks B to link. `my_party_name` = how A's books name B."""
    me = platform.get_profile(st, tenant)
    if not me.get("settings", {}).get("network_sharing", True):
        raise PermissionError("network sharing is switched off in your settings")
    peer = platform.tenant_for_code(st, peer_code)
    if not peer:
        raise ValueError("no business with this network code")
    if peer == tenant:
        raise ValueError("cannot link a business to itself")
    lid = link_id(tenant, peer)
    pp = platform.get_profile(st, peer)
    link = {"id": lid, "a": tenant, "b": peer, "a_name": me["name"], "b_name": pp["name"], "a_party": my_party_name.strip()[:80],
            "b_party": None, "status": "requested", "requested_by": actor, "created": _now(), "consent": {"a": _now()}}
    if not st.put_new(PLATFORM, f"LINK#{lid}", link):
        existing = st.get(PLATFORM, f"LINK#{lid}")
        if existing and existing["status"] in ("revoked", "declined"):
            st.put(PLATFORM, f"LINK#{lid}", link)  # a fresh request after a revoke
        else:
            raise PermissionError(f"conflict: a link between these businesses already exists ({existing['status'] if existing else '?'})")
    st.put(tenant, f"NETLINK#{lid}", {"id": lid})
    st.put(peer, f"NETLINK#{lid}", {"id": lid})
    st.audit(tenant, actor, "network.link_requested", {"link": lid, "peer": peer})
    st.audit(peer, "zariya-network", "network.link_request_received", {"link": lid, "from": tenant})
    return link


def accept_link(st: Store, tenant: str, lid: str, my_party_name: str, actor: str) -> dict:
    link = get_link(st, lid, tenant)
    if _side(link, tenant) != "b":
        raise PermissionError("only the invited business can accept")
    if link["status"] != "requested":
        raise PermissionError(f"conflict: link is {link['status']}")
    new = link | {"status": "active", "b_party": my_party_name.strip()[:80], "accepted": _now(),
                  "consent": {**link.get("consent", {}), "b": _now()}}
    if not st.transition(PLATFORM, f"LINK#{lid}", "requested", new):
        raise PermissionError("conflict: the link changed at the same moment, reload")
    st.audit(tenant, actor, "network.link_accepted", {"link": lid, "peer": link["a"]})
    st.audit(link["a"], "zariya-network", "network.link_active", {"link": lid, "peer": tenant})
    return new


def revoke_link(st: Store, tenant: str, lid: str, actor: str, decline: bool = False) -> dict:
    link = get_link(st, lid, tenant)
    new = link | {"status": "declined" if decline else "revoked", "revoked_by": tenant, "revoked_at": _now()}
    st.put(PLATFORM, f"LINK#{lid}", new)
    st.audit(tenant, actor, "network.link_revoked", {"link": lid})
    st.audit(link["b"] if tenant == link["a"] else link["a"], "zariya-network", "network.link_revoked_by_peer", {"link": lid})
    return new


# ------------------------------------------------------------------ matching
def _party_ids(ds: Dataset, name: str, role: str) -> set[str]:
    """The ONE party this link is about: the best name match (>= 0.8), plus only near-identical spellings of it.
    Never a fuzzy family ("Nadeem Malik General Store" is not "Bilal Malik General Store"): another
    customer's documents must not leak into the shared view."""
    if not name:
        return set()
    scored = [(name_similarity(name, p.name), p.id) for p in ds.parties.values() if role in p.roles or not p.roles]
    scored = [x for x in scored if x[0] >= 0.8]
    if not scored:
        return set()
    best = max(sc for sc, _ in scored)
    return {pid for sc, pid in scored if sc >= best - 0.02 and sc >= 0.9} or {max(scored)[1]}


def _docs(ds: Dataset, ids: set[str], kind: str) -> list[dict]:
    out = []
    src = ds.sales if kind == "sale" else ds.purchases
    for d in src:
        if d.party_id in ids:
            out.append({"id": d.id, "date": d.date, "total": d.total, "paid": d.paid or 0,
                        "lines": [{"item": ds.items[l.item_id].name if l.item_id in ds.items else l.item_id, "qty": l.qty, "uom": l.uom, "rate": l.rate}
                                  for l in d.lines],
                        "source": d.provenance[0].source if d.provenance else "", "proof": d.provenance[0].cite() if d.provenance else "",
                        "raw": d.provenance[0].raw[:160] if d.provenance else "",
                        "in_books": not any(f.startswith("only_in_") for f in d.flags)})
    return sorted(out, key=lambda x: x["date"])


def _pays(ds: Dataset, ids: set[str], direction: str) -> list[dict]:
    return sorted([{"id": p.id, "date": p.date, "amount": p.amount, "proof": p.provenance[0].cite() if p.provenance else "",
                    "source": p.provenance[0].source if p.provenance else ""}
                   for p in ds.payments if p.party_id in ids and p.direction == direction], key=lambda x: x["date"])


def _days(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _item_id(kind: str, a: str | None, b: str | None) -> str:
    return "N-" + hashlib.sha1(f"{kind}|{a}|{b}".encode()).hexdigest()[:10]


def match(seller_docs: list[dict], buyer_docs: list[dict], key: str = "total") -> tuple[list[dict], list[dict], list[dict]]:
    """Greedy match by date window, then closest amount. Returns (pairs, only_seller, only_buyer)."""
    used: set[str] = set()
    pairs, only_s = [], []
    by_date = sorted(buyer_docs, key=lambda x: x["date"])
    for s in seller_docs:
        best, best_key = None, None
        for b in by_date:
            if b["id"] in used or _days(s["date"], b["date"]) > DATE_WINDOW:
                continue
            diff = abs(s[key] - b[key]) / max(1.0, s[key])
            k = (diff, _days(s["date"], b["date"]))
            if diff <= 0.5 and (best_key is None or k < best_key):
                best, best_key = b, k
        if best is None:
            only_s.append(s)
        else:
            used.add(best["id"])
            pairs.append((s, best))
    only_b = [b for b in buyer_docs if b["id"] not in used]
    return pairs, only_s, only_b


def _orient(link: dict, books: dict[str, Dataset]) -> str:
    """Which side sells? Decided from the data (whoever asked for the link): the side whose books hold more sales
    to the other, plus the other side's purchases from it."""
    def score(s: str) -> int:
        o = "b" if s == "a" else "a"
        sells = _docs(books[s], _party_ids(books[s], link[f"{s}_party"], "customer"), "sale")
        buys = _docs(books[o], _party_ids(books[o], link[f"{o}_party"], "supplier"), "purchase")
        return len(sells) + len(buys)
    return "a" if score("a") >= score("b") else "b"


def reconcile_link(st: Store, tenant: str, lid: str) -> dict:
    link = get_link(st, lid, tenant)
    if link["status"] != "active":
        raise PermissionError(f"link is {link['status']}: both owners must consent first")
    books = {"a": full_books(st, link["a"]), "b": full_books(st, link["b"])}
    S = _orient(link, books)  # seller side; the other side buys (the distributor/retailer case)
    B = "b" if S == "a" else "a"
    sn, bn = link[f"{S}_name"], link[f"{B}_name"]
    s_ids = _party_ids(books[S], link[f"{S}_party"], "customer")
    b_ids = _party_ids(books[B], link[f"{B}_party"], "supplier")
    sales, purchases = _docs(books[S], s_ids, "sale"), _docs(books[B], b_ids, "purchase")
    pay_in, pay_out = _pays(books[S], s_ids, "in"), _pays(books[B], b_ids, "out")
    pairs, only_s, only_b = match(sales, purchases)
    ppairs, ponly_s, ponly_b = match(pay_in, pay_out, key="amount")
    items = []

    def add(kind: str, sdoc, bdoc, diff: float, text: str = "", prefix: str = "doc") -> None:
        items.append({"id": _item_id(prefix, sdoc["id"] if sdoc else None, bdoc["id"] if bdoc else None), "type": kind,
                      f"{S}_doc": sdoc, f"{B}_doc": bdoc, "difference": diff, "text": text})

    for x, y in pairs:
        diff = round(y["total"] - x["total"], 2)
        if abs(diff) <= AMOUNT_TOL * max(1, x["total"]):
            add("matched", x, y, 0)
        else:
            add("amount_differs", x, y, diff, f"{x['date']}: {sn} ke bill mein {_rs(x['total'])}, {bn} ki books mein {_rs(y['total'])}")
    for x in only_s:
        add(f"only_in_{S}", x, None, -x["total"],
            f"{x['date']}: {sn} ne {_rs(x['total'])} ka maal bheja/bill kiya, {bn} ki books mein yeh khareed nahi"
            + ("" if x["in_books"] else f" (yeh {sn} ki apni books mein bhi sirf {x['source']} mein hai)"))
    for y in only_b:
        add(f"only_in_{B}", None, y, y["total"], f"{y['date']}: {bn} ki books mein {_rs(y['total'])} ki khareed, {sn} ki books mein yeh bill nahi")
    for x, y in ppairs:
        if abs(x["amount"] - y["amount"]) > 1:
            add("payment_differs", x, y, round(y["amount"] - x["amount"], 2),
                f"{x['date']}: payment {sn} ke hisaab se {_rs(x['amount'])}, {bn} ke hisaab se {_rs(y['amount'])}", "pay")
    for x in ponly_s:
        add(f"payment_only_in_{S}", x, None, x["amount"],
            f"{x['date']}: {sn} ne {_rs(x['amount'])} wasool likha, {bn} ki books mein yeh payment nahi", "pay")
    for y in ponly_b:
        add(f"payment_only_in_{B}", None, y, -y["amount"],
            f"{y['date']}: {bn} ne {_rs(y['amount'])} payment likhi, {sn} ki books mein yeh wasooli nahi", "pay")
    decisions = _decisions(st, lid)
    for it in items:
        it["decisions"] = decisions.get(it["id"], {})
        it["state"] = "matched" if it["type"] == "matched" else _state(it["decisions"])
    s_bal = round(sum(x["total"] - x["paid"] for x in sales) - sum(p["amount"] for p in pay_in), 2)
    b_bal = round(sum(y["total"] - y["paid"] for y in purchases) - sum(p["amount"] for p in pay_out), 2)
    bal = {S: s_bal, B: b_bal}
    docs = {S: len(sales), B: len(purchases)}
    side = _side(link, tenant)
    open_items = [i for i in items if i["type"] != "matched"]
    out = {"link": {k: link[k] for k in ("id", "a", "b", "a_name", "b_name", "a_party", "b_party", "status")}, "me": side, "seller": S,
           "summary": {"documents_a": docs["a"], "documents_b": docs["b"], "matched": sum(1 for i in items if i["type"] == "matched"),
                       "differences": len(open_items), "resolved": sum(1 for i in open_items if i["state"] == "resolved"),
                       "disputed": sum(1 for i in open_items if i["state"] == "disputed"),
                       "balance_a_says": bal["a"], "balance_b_says": bal["b"], "balance_gap": round(bal["a"] - bal["b"], 2),
                       "text": f"{sn} ke hisaab se {bn} par {_rs(s_bal)} baqaya; {bn} ke hisaab se {_rs(b_bal)}. Farq {_rs(abs(s_bal - b_bal))}."},
           "items": sorted(items, key=lambda i: (i["type"] == "matched", -abs(i["difference"])))[:300],
           "privacy": "Sirf in do businesses ke darmiyan ke documents dikhaye gaye hain."}
    st.put_blob(tenant, f"network/{lid}.json", out)
    return out


def _decisions(st: Store, lid: str) -> dict[str, dict]:
    out: dict[str, dict] = defaultdict(dict)
    for d in st.query(PLATFORM, f"NETDEC#{lid}#", limit=2000):
        out[d["item"]][d["side"]] = d
    return out


def _state(dec: dict) -> str:
    a, b = dec.get("a", {}).get("decision"), dec.get("b", {}).get("decision")
    if not a and not b:
        return "open"
    if not a or not b:
        one = a or b
        return "resolved" if one == "agree_with_peer" else "waiting"
    if a == "investigate" or b == "investigate":
        return "investigating"
    if a == "mine_is_right" and b == "mine_is_right":
        return "disputed"
    return "resolved"


def decide_item(st: Store, tenant: str, lid: str, item_id: str, decision: str, actor: str, note: str = "") -> dict:
    if decision not in ("agree_with_peer", "mine_is_right", "investigate"):
        raise ValueError("decision must be agree_with_peer, mine_is_right or investigate")
    link = get_link(st, lid, tenant)
    side = _side(link, tenant)
    last = st.get_blob(tenant, f"network/{lid}.json") or reconcile_link(st, tenant, lid)
    item = next((i for i in last["items"] if i["id"] == item_id), None)
    if not item or item["type"] == "matched":
        raise ValueError("difference not found (run the match again)")
    sk = f"NETDEC#{lid}#{item_id}#{side}"
    prev = st.get(PLATFORM, sk)
    others = _decisions(st, lid).get(item_id, {})
    if _state(others) == "resolved" and prev:
        raise PermissionError("conflict: this difference is already resolved")
    rec = {"item": item_id, "side": side, "decision": decision, "by": actor, "at": _now(), "note": note[:300], "status": "decided"}
    st.put(PLATFORM, sk, rec)
    st.audit(tenant, actor, "network.decide", {"link": lid, "item": item_id, "decision": decision, "type": item["type"]})
    proposal = None
    if decision == "agree_with_peer":
        proposal = _fix_my_books(st, tenant, side, link, item, actor, last.get("seller", "a"))
    others[side] = rec
    return {"item": item_id, "state": _state(others), "decisions": others, "proposal": proposal}


def _fix_my_books(st: Store, tenant: str, side: str, link: dict, item: dict, actor: str, seller: str = "a") -> dict | None:
    """If I agree that my books miss a document the peer has, prepare it as a pending proposal in MY business."""
    from .service.common import load_master
    from .sync import propose
    peer = "b" if side == "a" else "a"
    peer_doc = item.get(f"{peer}_doc")
    missing_for_me = item["type"] == f"only_in_{peer}"
    if not missing_for_me or not peer_doc:
        return None
    my_name_for_peer = link["a_party"] if side == "a" else link["b_party"]
    kind = "sale" if side == seller else "purchase"
    ev = {"kind": kind, "party": my_name_for_peer, "source_line": 1, "confidence": 0.95, "date": _ddmmyyyy(peer_doc["date"]),
          "lines": [{"item": l["item"], "qty": str(l["qty"]), "unit": l["uom"], "rate": str(l["rate"])} for l in peer_doc["lines"]],
          "note": "Zariya Network"}
    ps = propose(st, tenant, load_master(st, tenant), photo_events=[ev], transcript=[f"Zariya Network: {item['text']}"[:300]],
                 photo_name=f"network:{link['id']}", sender="Zariya Network", channel="network")
    st.audit(tenant, actor, "network.proposal_created", {"link": link["id"], "item": item["id"], "proposals": [p["id"] for p in ps]})
    return {"ids": [p["id"] for p in ps], "summary": [p["summary"] for p in ps]}


def _ddmmyyyy(iso: str) -> str:
    y, m, d = iso.split("-")
    return f"{d}/{m}/{y}"
