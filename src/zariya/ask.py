"""Ask agent: Roman Urdu / English questions answered from the ERP, read-only.
The model only chooses a tool and phrases the answer; every number is computed here in code
from ERP reads, and the final answer is checked so it contains no number the tools did not produce."""
from __future__ import annotations

import os
import re
import time
from datetime import date, timedelta
from typing import Any

from .adapters.base import ERPAdapter
from .cleaning.normalize import name_similarity

TOOLS = [
    {"name": "top_receivables", "description": "Who owes the shop money (udhaar / baqi / receivable), largest first.",
     "inputSchema": {"json": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}}}}},
    {"name": "party_balance", "description": "How much one customer owes (udhaar of a named customer).",
     "inputSchema": {"json": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"name": "sales_summary", "description": "Sales (bikri) totals in a date range, grouped by item, party or day.",
     "inputSchema": {"json": {"type": "object", "properties": {
         "date_from": {"type": "string", "description": "YYYY-MM-DD"}, "date_to": {"type": "string", "description": "YYYY-MM-DD"},
         "group_by": {"type": "string", "enum": ["item", "party", "day"]}, "party": {"type": "string"}, "item": {"type": "string"}},
         "required": ["group_by"]}}},
    {"name": "stock", "description": "Current stock (maal) on hand, optionally for one item.",
     "inputSchema": {"json": {"type": "object", "properties": {"item": {"type": "string"}}}}},
]

ROUTER_SYSTEM = ("You route a shop owner's question (Roman Urdu, Urdu or English) to exactly one read-only tool. "
                 "Today is {today}. Convert relative dates (aaj, kal, is hafte, pichle mahine, this month) to YYYY-MM-DD. "
                 "If the question is not about this shop's sales, udhaar, payments or stock, call top_receivables with limit 0.")
ANSWER_SYSTEM = ("You are Zariya AI. Answer the shop owner in short, friendly Roman Urdu written in Latin letters (2-3 sentences; "
                 "use Urdu script only if the question itself is in Urdu script). The shop owner is the seller: say 'aap ne X ko becha'. Use ONLY the numbers in the "
                 "<result> JSON, written exactly as given in its 'display' fields. Never calculate, round or invent numbers. "
                 "If the result is empty, say the ERP has no matching records.")


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def _best(name: str, options: list[str]) -> str | None:
    scored = sorted(((name_similarity(name, o), o) for o in options), reverse=True)
    return scored[0][1] if scored and scored[0][0] >= 0.6 else None


def run_tool(adapter: ERPAdapter, tool: str, args: dict) -> dict:
    if tool == "top_receivables":
        rows = [r for r in adapter.receivables() if r["amount"] > 0.5]
        limit = int(args.get("limit") or 5)
        top = rows[:limit]
        ctx = rows[:max(limit, 8)]  # chart shows context even when the question asks for "the top one"
        total = round(sum(r["amount"] for r in rows), 2)
        return {"title": "Udhaar (receivables) by customer", "total": total, "display": {"total": _rs(total), "customers": str(len(rows))},
                "rows": [{"party": r["party"], "amount": r["amount"], "display": _rs(r["amount"])} for r in top],
                "chart": {"type": "bar", "labels": [r["party"] for r in ctx], "values": [r["amount"] for r in ctx], "unit": "PKR"},
                "cites": [{"label": r["party"], "url": r.get("ref_url", "")} for r in top]}
    if tool == "party_balance":
        rows = adapter.receivables()
        who = _best(args.get("name", ""), [r["party"] for r in rows])
        if not who:
            return {"title": f"Udhaar: {args.get('name')}", "rows": [], "display": {"note": "customer not found / koi udhaar nahi"}, "cites": []}
        r = next(x for x in rows if x["party"] == who)
        return {"title": f"Udhaar: {who}", "total": r["amount"], "display": {"party": who, "total": _rs(r["amount"])},
                "rows": [{"party": who, "amount": r["amount"], "display": _rs(r["amount"])}], "chart": None,
                "cites": [{"label": who, "url": r.get("ref_url", "")}]}
    if tool == "sales_summary":
        lines = adapter.sales_lines()
        df, dt = args.get("date_from") or "0000-01-01", args.get("date_to") or "9999-12-31"
        sel = [l for l in lines if df <= str(l["date"])[:10] <= dt]
        if args.get("party"):
            who = _best(args["party"], list({l["party"] for l in sel}))
            sel = [l for l in sel if l["party"] == who]
        if args.get("item"):
            it = _best(args["item"], list({l["item"] for l in sel}))
            sel = [l for l in sel if l["item"] == it]
        key = {"item": "item", "party": "party", "day": "date"}[args.get("group_by", "item")]
        agg: dict[str, dict] = {}
        for l in sel:
            g = agg.setdefault(str(l[key])[:10] if key == "date" else l[key], {"amount": 0.0, "qty": 0.0, "docs": set(), "url": l.get("ref_url", "")})
            g["amount"] += float(l["amount"])
            g["qty"] += float(l["qty"])
            g["docs"].add(l["doc"])
        order = sorted(agg.items(), key=(lambda kv: kv[0]) if key == "date" else (lambda kv: -kv[1]["amount"]))
        total = round(sum(g["amount"] for _, g in order), 2)
        return {"title": f"Sales {df if df != '0000-01-01' else ''} {('to ' + dt) if dt != '9999-12-31' else ''}".strip(), "total": total,
                "display": {"total": _rs(total), "invoices": str(len({l['doc'] for l in sel}))},
                "rows": [{"group": k, "amount": round(g["amount"], 2), "qty": g["qty"], "display": _rs(g["amount"]), "qty_display": f"{g['qty']:g}"} for k, g in order],
                "chart": {"type": "line" if key == "date" else "bar", "labels": [k for k, _ in order], "values": [round(g["amount"], 2) for _, g in order], "unit": "PKR"},
                "cites": [{"label": d, "url": next((l.get("ref_url", "") for l in sel if l["doc"] == d), "")} for d in sorted({l["doc"] for l in sel})[:10]]}
    if tool == "stock":
        rows = adapter.stock_levels()
        if args.get("item"):
            it = _best(args["item"], [r["item"] for r in rows])
            rows = [r for r in rows if r["item"] == it]
        return {"title": "Stock on hand", "display": {"items": str(len(rows))},
                "rows": [{"item": r["item"], "qty": r["qty"], "uom": r.get("uom", ""), "display": f"{r['qty']:g} {r.get('uom', '')}".strip()} for r in rows],
                "chart": {"type": "bar", "labels": [r["item"] for r in rows], "values": [r["qty"] for r in rows], "unit": "qty"},
                "cites": [{"label": r["item"], "url": r.get("ref_url", "")} for r in rows[:10]]}
    raise ValueError(f"unknown tool {tool}")


def resolve_dates(q: str, today: date) -> dict:
    """Relative dates are resolved in code (models get these wrong)."""
    s = q.lower()
    first = today.replace(day=1)
    if re.search(r"pichl[ae] mahin|last month|guzisht[ae] mahin", s):
        end = first - timedelta(days=1)
        return {"date_from": end.replace(day=1).isoformat(), "date_to": end.isoformat()}
    if re.search(r"is mahin|this month|mahine bhar", s):
        return {"date_from": first.isoformat(), "date_to": today.isoformat()}
    if re.search(r"pichl[ae] haft|last week", s):
        return {"date_from": (today - timedelta(days=today.weekday() + 7)).isoformat(), "date_to": (today - timedelta(days=today.weekday() + 1)).isoformat()}
    if re.search(r"is haft|this week", s):
        return {"date_from": (today - timedelta(days=today.weekday())).isoformat(), "date_to": today.isoformat()}
    if re.search(r"\baaj\b|today", s):
        return {"date_from": today.isoformat(), "date_to": today.isoformat()}
    if re.search(r"\bkal\b|yesterday", s):
        y = (today - timedelta(days=1)).isoformat()
        return {"date_from": y, "date_to": y}
    months = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
    for name, num in months.items():
        if name in s or name[:3] + " " in s + " ":
            yr = today.year if num <= today.month else today.year - 1
            start = date(yr, num, 1)
            end = (date(yr + (num == 12), num % 12 + 1, 1) - timedelta(days=1))
            return {"date_from": start.isoformat(), "date_to": end.isoformat()}
    return {}


def keyword_route(q: str, today: date) -> tuple[str, dict]:
    s = q.lower()
    if re.search(r"stock|maal|inventory|kitna (bacha|para)|godown", s):
        return "stock", {}
    if re.search(r"sale|bikri|becha|bika|sell", s):
        df = today.replace(day=1).isoformat() if re.search(r"mahin|month", s) else (today - timedelta(days=6)).isoformat() if re.search(r"hafte|week", s) else None
        return "sales_summary", {"group_by": "item", **({"date_from": df, "date_to": today.isoformat()} if df else {})}
    return "top_receivables", {"limit": 5}


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_ok(answer: str, result: dict) -> bool:
    """Every number in the answer must appear in the tool result (display strings or raw values)."""
    allowed: set[str] = set()

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, (int, float)):
            allowed.update({f"{v:g}", f"{v:,.0f}".replace(",", ""), f"{round(v)}"})
        elif isinstance(v, str):
            allowed.update(m.replace(",", "") for m in _NUM.findall(v))
    walk(result)
    for m in _NUM.findall(answer):
        n = m.replace(",", "").rstrip(".")
        if n not in allowed and not (n.isdigit() and int(n) <= 31):
            return False
    return True


def template_answer(tool: str, result: dict) -> str:
    rows = result.get("rows", [])
    if not rows:
        return "ERP mein is sawal ke liye koi record nahi mila."
    if tool == "top_receivables":
        if len(rows) == 1:
            r = rows[0]
            return (f"Sab se zyada udhaar {r['party']} ki taraf hai: {r['display']}. "
                    f"Kul udhaar {result['display']['total']} hai ({result['display']['customers']} customers).")
        top = "; ".join(f"{r['party']}: {r['display']}" for r in rows)
        return f"Sab se zyada udhaar: {top}. Kul udhaar {result['display']['total']} hai."
    if tool == "party_balance":
        return f"{result['display']['party']} ka udhaar {result['display']['total']} hai."
    if tool == "sales_summary":
        top = "; ".join(f"{r['group']}: {r['display']}" for r in rows[:5])
        return f"Is muddat ki kul bikri {result['display']['total']} hai ({result['display']['invoices']} invoices). {top}."
    return "Stock: " + "; ".join(f"{r['item']}: {r['display']}" for r in rows[:8]) + "."


def ask(question: str, adapter: ERPAdapter, *, use_llm: bool = True, today: date | None = None) -> dict:
    t0 = time.time()
    today = today or date.today()
    question = question.strip()[:500]
    tool, args, model = None, {}, "rules"
    if use_llm:
        try:
            from .ai.bedrock import converse
            r = converse(ROUTER_SYSTEM.format(today=today.isoformat()),
                         [{"role": "user", "content": [{"text": f"<data>{question}</data>"}]}],
                         tools=TOOLS, tool_choice="any", tier="fast", user_facing=True, max_tokens=400)
            if r["tool_uses"]:
                tool, args, model = r["tool_uses"][0]["name"], r["tool_uses"][0]["input"] or {}, r["model"]
            elif r.get("stop_reason") == "guardrail_intervened":
                return {"answer": "Maaf kijiye, main sirf aap ke karobar (sales, udhaar, stock) ke sawal ka jawab de sakta hoon.",
                        "blocked": True, "chart": None, "cites": [], "tool": None}
        except Exception:
            tool = None
    if tool not in {t["name"] for t in TOOLS}:
        tool, args = keyword_route(question, today)
    if tool == "sales_summary":
        args = {**args, **resolve_dates(question, today)}
        for k in ("date_from", "date_to"):
            if args.get(k) and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(args[k])):
                args.pop(k)
    if tool == "top_receivables" and args.get("limit") == 0:
        return {"answer": "Main sirf aap ke karobar ke data (sales, udhaar, stock) ke bare mein bata sakta hoon.", "chart": None,
                "cites": [], "tool": None, "model": model}
    result = run_tool(adapter, tool, args)
    answer, verified = template_answer(tool, result), True
    answer_model = "template"
    if use_llm and result.get("rows") and os.environ.get("ZARIYA_ASK_PHRASING", "template") == "llm":
        try:
            from .ai.bedrock import converse
            import json
            slim = {k: result[k] for k in ("title", "display", "rows") if k in result}
            r = converse(ANSWER_SYSTEM, [{"role": "user", "content": [{"text": f"<data>Question: {question}</data>\n<result>{json.dumps(slim, ensure_ascii=False)[:6000]}</result>"}]}],
                         tier="strong", user_facing=True, max_tokens=300, temperature=0.2)
            cand = (r.get("text") or "").replace("**", "").strip()
            script_ok = bool(re.search(r"[؀-ۿ]", question)) or not re.search(r"[؀-ۿ]", cand)
            if cand and script_ok and numbers_ok(cand, result):
                answer, answer_model = cand, r.get("model", "llm")
            else:
                verified = False  # model wrote a number we did not compute: fall back to the template
        except Exception:
            pass
    return {"answer": answer, "tool": tool, "args": args, "result": result, "chart": result.get("chart"), "cites": result.get("cites", []),
            "erp": adapter.key, "model": model, "answer_model": answer_model, "llm_answer_rejected": not verified, "ms": int((time.time() - t0) * 1000)}
