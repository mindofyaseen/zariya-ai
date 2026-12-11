"""Generate FICTIONAL "full books" for Al-Noor Traders (a made-up Karachi FMCG distributor) at scale.

    python scripts/make_scale_data.py --clients 500     # -> sample_data/al_noor_full_500/
    python scripts/make_scale_data.py --clients 5000    # -> sample_data/al_noor_full_5000/

Outputs (all clearly labelled SAMPLE DATA, fictional people, shops and numbers; the 0399 mobile
prefix is not allocated in Pakistan):
  al_noor_clients.xlsx       Clients sheet (name, mobile, area, udhaar on 31/10/2026, credit limit) + Stock sheet
  al_noor_orders.xlsx        Sales ledger 1 Nov - 10 Dec 2026: invoices (one row per line) and receipts
  al_noor_whatsapp_chats.zip one Android-format export per client: "WhatsApp Chat with <contact>.txt"
  answer_key.json            what was planted (duplicates, leakage, mismatches, promises), for tests and judges

Seeded and deterministic. The planted rates are close to, not exactly, the targets below.
"""
from __future__ import annotations

import argparse
import io
import json
import random
import zipfile
from datetime import date, timedelta
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parents[1] / "sample_data"
LABEL = "SAMPLE DATA - fictional people and businesses (Zariya AI demo)"
OWNER = "Al-Noor Traders"
START, END = date(2026, 11, 1), date(2026, 12, 10)

RATES = {"chat_delivery": 0.85, "leakage": 0.05, "mismatch": 0.04, "chat_payment_missing_in_books": 0.08,
         "sheet_receipt_in_chat": 0.7, "promise": 0.35, "llm_style": 0.04}

# name, unit, rate, cost, per_carton, short name used in chat (unique 2-word subset of the name)
ITEMS = [
    ("Lipton Yellow Label 950g", "ctn", 4500, 4100, 12, "Lipton 950g"),
    ("Tapal Danedar 950g", "ctn", 4300, 3950, 12, "Tapal 950g"),
    ("Tapal Family Mixture 475g", "ctn", 5200, 4800, 24, "Family Mixture"),
    ("Dalda Ghee 5kg", "tin", 2650, 2480, None, "Dalda 5kg"),
    ("Dalda Cooking Oil 1L", "ctn", 6100, 5700, 12, "Dalda 1L"),
    ("Habib Cooking Oil 5L", "tin", 2550, 2390, None, "Habib 5L"),
    ("Sufi Banaspati 1kg", "ctn", 6300, 5900, 12, "Sufi 1kg"),
    ("Super Basmati Rice 25kg", "bori", 9500, 8800, None, "Basmati 25kg"),
    ("Sella Rice 25kg", "bori", 7800, 7200, None, "Sella 25kg"),
    ("Chakki Atta 10kg", "bag", 1350, 1250, None, "Atta 10kg"),
    ("Sugar 50kg", "bori", 7400, 7050, None, "Cheeni 50kg"),
    ("Lux Soap 98g", "darjan", 1150, 1020, 6, "Lux 98g"),
    ("Lifebuoy Soap 98g", "darjan", 1080, 960, 6, "Lifebuoy 98g"),
    ("Safeguard Soap 95g", "darjan", 1320, 1180, 6, "Safeguard 95g"),
    ("Surf Excel 1kg", "ctn", 8640, 7860, 12, "Surf 1kg"),
    ("Ariel 1kg", "ctn", 9120, 8400, 12, "Ariel 1kg"),
    ("Bonus Tristar 1kg", "ctn", 4560, 4180, 12, "Bonus 1kg"),
    ("Vim Bar 290g", "ctn", 3600, 3240, 36, "Vim 290g"),
    ("Shan Biryani Masala", "ctn", 6900, 6300, 72, "Shan Biryani"),
    ("National Salt 800g", "ctn", 1450, 1300, 24, "Namak 800g"),
    ("Nestle Milkpak 1L", "ctn", 3960, 3700, 12, "Milkpak 1L"),
    ("Olpers Milk 1L", "ctn", 3900, 3640, 12, "Olpers 1L"),
    ("Pepsi 1.5L", "ctn", 1560, 1420, 6, "Pepsi 1.5L"),
    ("Coca Cola 1.5L", "ctn", 1560, 1420, 6, "Coke 1.5L"),
    ("Nestle Pure Life 1.5L", "ctn", 720, 640, 6, "Pure Life"),
    ("Peek Freans Sooper", "ctn", 2880, 2620, 24, "Sooper biscuit"),
    ("LU Prince Biscuit", "ctn", 2640, 2400, 24, "Prince biscuit"),
    ("Colgate Toothpaste 100g", "darjan", 2280, 2050, 12, "Colgate 100g"),
    ("Head & Shoulders 185ml", "darjan", 6600, 6050, 12, "Head Shoulders"),
    ("Dettol Soap 85g", "darjan", 1260, 1120, 6, "Dettol 85g"),
]

FIRST = ["Bilal", "Rashid", "Akram", "Nadeem", "Shabbir", "Tariq", "Imran", "Kashif", "Faisal", "Asif", "Zubair",
         "Sajid", "Waseem", "Naveed", "Javed", "Khalid", "Arif", "Shahid", "Irfan", "Adnan", "Farhan", "Junaid",
         "Kamran", "Rizwan", "Salman", "Usman", "Yasir", "Zeeshan", "Haroon", "Hamid", "Ijaz", "Iqbal", "Jamil",
         "Latif", "Mansoor", "Mushtaq", "Nasir", "Obaid", "Pervaiz", "Qasim", "Rafiq", "Saleem", "Tanveer",
         "Wajid", "Zahid", "Aamir", "Babar", "Danish", "Ehsan", "Fahad", "Ghulam", "Hassan", "Ishtiaq", "Jawad",
         "Khurram", "Majid", "Nabeel", "Owais", "Rehan", "Sohail", "Talha", "Umair", "Waqar", "Yousuf", "Zafar",
         "Anwar", "Bashir", "Dilawar", "Fazal", "Gulzar", "Hanif", "Ismail", "Jalal", "Karim", "Liaquat",
         "Munir", "Noman", "Raees", "Shakeel", "Taufeeq"]
SECOND = ["Qureshi", "Siddiqui", "Ansari", "Memon", "Chaudhry", "Butt", "Sheikh", "Malik", "Mirza", "Baig", "Khan",
          "Abbasi", "Rajput", "Awan", "Bhatti", "Durrani", "Farooqi", "Gilani", "Hashmi", "Jatoi", "Kazmi",
          "Lodhi", "Mughal", "Niazi", "Paracha", "Rana", "Saeedi", "Tirmizi", "Usmani", "Warsi", "Yazdani",
          "Zaidi", "Afridi", "Bukhari", "Dogar", "Ghauri", "Hamdani", "Jafri", "Kiyani", "Leghari", "Makhdoom",
          "Naqvi", "Pirzada", "Rizvi", "Shah", "Talpur", "Wattoo", "Bangash", "Chishti", "Detho", "Gondal",
          "Haideri", "Jamali", "Kakar", "Lashari", "Marri", "Noorani", "Panhwar", "Rind", "Soomro", "Tareen",
          "Unar", "Vohra", "Wazir", "Zardari", "Arain", "Brohi", "Channa", "Dahri", "Gabol"]
SUFFIX = ["General Store", "Kiryana Store", "Traders", "Mart", "Super Store", "& Sons", "Provision Store",
          "Cash & Carry", "Medical & General", "Store", "Departmental Store", "Wholesale"]
AREAS = ["Saddar", "Gulshan", "Korangi", "Malir", "North Karachi", "Orangi", "Landhi", "Lyari", "Nazimabad",
         "Liaquatabad", "Shah Faisal", "Gulistan-e-Jauhar", "Federal B Area", "Baldia", "Kemari", "Surjani",
         "New Karachi", "Model Colony", "Defence View", "Mehmoodabad"]
WEEKDAYS = [("somwar", "Monday"), ("mangal", "Tuesday"), ("budh", "Wednesday"), ("jumeraat", "Thursday"),
            ("jumma", "Friday"), ("hafta", "Saturday"), ("itwar", "Sunday")]


def money(n: float) -> str:
    return f"{n:,.0f}"


def messy_amount(rng: random.Random, n: float) -> object:
    r = rng.random()
    if n >= 100_000 and r < 0.15:
        return f"{n / 100_000:g} lakh"
    if r < 0.2 and n % 100 == 0:
        return f"{n / 1000:g}k"
    if r < 0.35:
        return f"{money(n)}/-"
    if r < 0.6:
        return money(n)
    return int(n)


def chat_time(rng: random.Random, hour_lo: int = 9, hour_hi: int = 21) -> str:
    h = rng.randint(hour_lo, hour_hi)
    m = rng.randint(0, 59)
    return f"{(h - 1) % 12 + 1}:{m:02d} {'am' if h < 12 else 'pm'}"


def build(n_clients: int, seed: int = 7) -> dict:
    rng = random.Random(seed * 100_003 + n_clients)
    pairs = [(f, s) for f in FIRST for s in SECOND]
    rng.shuffle(pairs)
    if n_clients > len(pairs):
        raise SystemExit(f"max {len(pairs)} clients")
    clients = []
    for i, (f, s) in enumerate(pairs[:n_clients]):
        suffix = rng.choice(SUFFIX)
        clients.append({
            "no": i + 1, "name": f"{f} {s} {suffix}", "first": f, "second": s,
            "phone": f"0399{3000000 + i * 13:07d}", "area": rng.choice(AREAS),
            "opening": round(rng.choice([0, 0, 0] + [rng.randint(2, 150) * 1000 for _ in range(5)]), -2),
            "limit": rng.choice([25_000, 50_000, 75_000, 100_000, 150_000, 200_000, 300_000]),
            "style": rng.choice(["good", "good", "good", "slow", "slow", "bad"]),  # payment behaviour
        })
    key = {"label": LABEL, "clients": n_clients, "duplicates": [], "leakage": [], "mismatch": [],
           "payments_missing_in_books": [], "promises": [], "llm_style_lines": 0}
    orders: list[list] = []
    chats: dict[str, list[tuple[date, str, str, str]]] = {}
    inv_no = rcpt_no = 0
    for c in clients:
        msgs: list[tuple[date, str, str, str]] = []  # (date, time, sender, text)
        contact = c["name"]
        c["contact"] = contact
        r = rng.random()
        if r < 0.12:
            contact = "+92 399 " + c["phone"][4:]  # unsaved contact -> matched by phone
            c["unsaved"] = True
        elif r < 0.32:
            contact = rng.choice([f"{c['first']} {c['second']}", f"{c['first']} bhai {c['second']}",
                                  f"{c['first']} {c['second']} ({c['area']})"])
        c["contact"] = contact
        cust = contact
        balance = c["opening"]
        n_inv = rng.randint(2, 5)
        days = sorted(rng.sample(range((END - START).days + 1), n_inv))
        events: list[tuple[date, str, dict]] = []
        for d_off in days:
            d = START + timedelta(days=d_off)
            lines = []
            for it in rng.sample(ITEMS, rng.randint(1, 3)):
                qty = rng.choice([1, 1, 2, 2, 3, 4, 5, 6, 10])
                lines.append({"item": it, "qty": qty, "rate": it[2]})
            total = sum(l["qty"] * l["rate"] for l in lines)
            paid = 0
            pr = rng.random()
            if pr < 0.25:
                paid = total
            elif pr < 0.4:
                paid = round(total * rng.choice([0.25, 0.5]), -2)
            inv_no += 1
            events.append((d, "invoice", {"no": f"INV-26-{inv_no:05d}", "lines": lines, "total": total, "paid": paid}))
            balance += total - paid
        # receipts (payments after the invoice), driven by payment style
        pay_days = sorted(rng.sample(range(3, (END - START).days + 1), rng.randint(1, 3)))
        share = {"good": 0.8, "slow": 0.45, "bad": 0.15}[c["style"]]
        to_collect = max(0, balance * share)
        for p_off in pay_days:
            if to_collect < 1000:
                break
            amt = round(to_collect / len(pay_days), -2)
            if amt < 500:
                continue
            rcpt_no += 1
            events.append((START + timedelta(days=p_off), "receipt", {"no": f"RCPT-26-{rcpt_no:05d}", "amount": amt}))
        events.sort(key=lambda e: (e[0], e[1]))

        for d, kind, ev in events:
            if kind == "invoice":
                in_chat = rng.random() < RATES["chat_delivery"]
                chat_lines = [dict(l) for l in ev["lines"]]
                if in_chat and rng.random() < RATES["mismatch"] / RATES["chat_delivery"]:
                    l = rng.choice(chat_lines)
                    if rng.random() < 0.6:
                        l["qty"] = l["qty"] + 1
                        what = "qty"
                    else:
                        l["rate"] = l["rate"] - 100
                        what = "rate"
                    key["mismatch"].append({"client": c["name"], "invoice": ev["no"], "date": d.isoformat(), "field": what,
                                            "item": l["item"][0]})
                # the sheet row(s)
                for j, l in enumerate(ev["lines"]):
                    it = l["item"]
                    row = [ev["no"], d.strftime("%d/%m/%Y"), c["name"], it[0], l["qty"], it[1], l["rate"],
                           l["qty"] * l["rate"], ev["paid"] if j == 0 and ev["paid"] else None]
                    orders.append(row)
                if in_chat:
                    if rng.random() < 0.6:
                        msgs.append((d, chat_time(rng, 8, 11), cust, _order_request(rng, chat_lines)))
                    msgs.append((d, chat_time(rng, 12, 19), OWNER, _delivery_text(rng, c, chat_lines, key)))
                    if ev["paid"]:
                        msgs.append((d, chat_time(rng, 19, 21), OWNER, f"{money(ev['paid'])} cash mil gaye, baqi udhaar mein likh diya"))
            else:  # receipt
                orders.append([ev["no"], d.strftime("%d/%m/%Y"), c["name"], None, None, None, None, None, ev["amount"]])
                if rng.random() < RATES["sheet_receipt_in_chat"]:
                    msgs.append((d, chat_time(rng, 9, 18), cust, _payment_text(rng, ev["amount"])))
                    msgs.append((d, chat_time(rng, 20, 22), OWNER, rng.choice(["Mil gaye, shukriya", "Received, JazakAllah", "Theek hai bhai, mil gaye"])))
        # leakage: delivered per WhatsApp, never billed in the sheet
        if rng.random() < RATES["leakage"] * 3.5:
            busy = {e[0] for e in events if e[1] == "invoice"}
            free = [START + timedelta(days=x) for x in range((END - START).days + 1)
                    if all(abs((START + timedelta(days=x) - b).days) > 3 for b in busy)]
            if free:
                d = rng.choice(free)
                lines = [{"item": it, "qty": rng.choice([1, 2, 3]), "rate": it[2]} for it in rng.sample(ITEMS, rng.randint(1, 2))]
                msgs.append((d, chat_time(rng, 12, 19), OWNER, _delivery_text(rng, c, lines, key, allow_llm=False)))
                key["leakage"].append({"client": c["name"], "date": d.isoformat(), "amount": sum(l["qty"] * l["rate"] for l in lines)})
        # payment received per WhatsApp, never written in the books
        if rng.random() < RATES["chat_payment_missing_in_books"] * 2.5:
            d = END - timedelta(days=rng.randint(0, 25))
            amt = rng.randint(2, 20) * 1000
            msgs.append((d, chat_time(rng, 9, 18), cust, _payment_text(rng, amt)))
            msgs.append((d, chat_time(rng, 20, 22), OWNER, "Mil gaye, shukriya"))
            key["payments_missing_in_books"].append({"client": c["name"], "date": d.isoformat(), "amount": amt})
        # payment promises (kept or broken)
        if c["style"] != "good" and rng.random() < RATES["promise"] * 2:
            d = END - timedelta(days=rng.randint(6, 20))
            ur, en = rng.choice(WEEKDAYS)
            ahead = (["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].index(en) - d.weekday()) % 7 or 7
            due = d + timedelta(days=ahead)
            amt = rng.randint(5, 40) * 1000
            msgs.append((d, chat_time(rng), OWNER, f"{c['first']} bhai, udhaar kaafi ho gaya hai, kuch payment kar dein"))
            msgs.append((d, chat_time(rng), cust, rng.choice([f"Bhai {ur} ko {money(amt)} de dunga", f"{en} tak {money(amt)} pakka bhej doonga",
                                                              f"{ur} ko {money(amt)} kar dunga in sha Allah"])))
            kept = c["style"] == "slow" and rng.random() < 0.5 and due <= END
            if kept:
                msgs.append((due, chat_time(rng, 9, 18), cust, _payment_text(rng, amt)))
                orders.append([f"RCPT-26-{(rcpt_no := rcpt_no + 1):05d}", due.strftime("%d/%m/%Y"), c["name"], None, None, None, None, None, amt])
            key["promises"].append({"client": c["name"], "said": d.isoformat(), "due": due.isoformat(), "amount": amt, "kept": kept})
        # chit-chat
        for _ in range(rng.randint(1, 4)):
            d = START + timedelta(days=rng.randint(0, (END - START).days))
            sender = rng.choice([cust, OWNER])
            msgs.append((d, chat_time(rng), sender, rng.choice(_CHITCHAT_CUST if sender == cust else _CHITCHAT_OWNER)))
        msgs.sort(key=lambda m: (m[0], _minutes(m[1])))
        chats[contact] = msgs
    # ---------------------------------------------------------------- messiness in the sheets
    client_rows = []
    for c in clients:
        phone = c["phone"]
        if rng.random() < 0.03 and not c.get("unsaved"):  # an unsaved contact must keep its phone in the sheet
            phone = ""
        elif rng.random() < 0.3:
            phone = rng.choice([f"+92 399 {phone[4:]}", f"0399-{phone[4:]}", f"92399{phone[4:]}"])
        client_rows.append([c["name"], phone, c["area"], messy_amount(rng, c["opening"]) if c["opening"] else "",
                            c["limit"]])
    for c in rng.sample(clients, max(2, n_clients // 50)):  # same shop typed twice: same phone, new spelling
        variant = rng.choice([c["name"].lower(), f"{c['first']} bhai {c['second']}", c["name"].replace("Store", "Str")])
        client_rows.append([variant, c["phone"], c["area"].lower(), "", ""])
        key["duplicates"].append({"of": c["name"], "as": variant, "by": "phone"})
    for c in rng.sample(clients, max(1, n_clients // 100)):  # typed again without a phone
        variant = f"{c['first']} {c['second']}"
        client_rows.append([variant, "", c["area"], "", ""])
        key["duplicates"].append({"of": c["name"], "as": variant, "by": "name"})
    rng.shuffle(client_rows)
    for row in rng.sample(orders, max(1, len(orders) // 200)):  # unreadable dates
        row[1] = ""
    for row in rng.sample([o for o in orders if o[3]], max(1, len(orders) // 100)):  # written prices
        row[6] = messy_amount(rng, row[6])
    for row in rng.sample([o for o in orders if o[3]], max(1, len(orders) // 60)):  # names typed loosely
        row[2] = rng.choice([row[2].lower(), row[2].replace(" Store", ""), row[2] + " "])
    key["counts"] = {"client_rows": len(client_rows), "order_rows": len(orders), "invoices": inv_no,
                     "chats": len(chats), "chat_messages": sum(len(v) for v in chats.values())}
    return {"clients": clients, "client_rows": client_rows, "orders": orders, "chats": chats, "key": key}


_CHITCHAT_CUST = ["Assalam o alaikum bhai", "Rate kya chal raha hai Tapal ka aaj kal?", "Gari kab tak aayegi?",
                  "Ok", "Theek hai", "Bhai thora jaldi bhej dena, dukan khali hai", "Eid ka stock kab aayega?",
                  "Lipton ka naya rate bata dein", "JazakAllah", "Kal dukan band hogi"]
_CHITCHAT_OWNER = ["Walaikum assalam", "Ji bhai", "Gari 4 baje tak pohanch jayegi", "Naya rate list bhej raha hoon",
                   "Shukriya", "Kal chhutti hai, parson maal aayega", "Ji theek hai"]


def _minutes(t: str) -> int:
    hm, ap = t.split()
    h, m = (int(x) for x in hm.split(":"))
    return (h % 12 + (12 if ap == "pm" else 0)) * 60 + m


def _qty_text(rng: random.Random, l: dict) -> str:
    it = l["item"]
    unit = {"ctn": "ctn", "tin": "tin", "bori": "bori", "bag": "bag", "darjan": "darjan"}[it[1]]
    return f"{l['qty']} {unit} {it[5]}"


def _order_request(rng: random.Random, lines: list[dict]) -> str:
    body = " aur ".join(_qty_text(rng, l) for l in lines)
    return rng.choice([f"Bhai {body} bhej dein", f"{body} chahiye aaj", f"Assalam o alaikum, {body} bhej do please"])


def _delivery_text(rng: random.Random, c: dict, lines: list[dict], key: dict, allow_llm: bool = True) -> str:
    total = sum(l["qty"] * l["rate"] for l in lines)
    if allow_llm and rng.random() < RATES["llm_style"]:
        key["llm_style_lines"] += 1  # free-form wording that the rules do not read; the LLM does
        l = lines[0]
        return f"{c['first']} bhai woh jo {l['item'][5]} ki {l['qty']} {l['item'][1]} aap ki taraf gayi thi, us ka hisaab {money(total)} bana hai"
    parts = [f"{_qty_text(rng, l)} {money(l['rate'])} wala" for l in lines]
    body = " aur ".join(parts)
    return rng.choice([f"{c['first']} bhai aaj {body} bhej diye. Bill {money(total)}",
                       f"Aap ka maal {body} bhej diya hai. Total {money(total)}",
                       f"{body} rawana kar diye, bill {money(total)}"])


def _payment_text(rng: random.Random, amt: float) -> str:
    return rng.choice([f"{money(amt)} easypaisa kar diye", f"Bhai {money(amt)} cash bhej diye hain larke ke haath",
                       f"Aaj {money(amt)} JazzCash kiye hain, check kar lein", f"{money(amt)} bank transfer kar diya hai"])


def write(out: Path, data: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Clients"
    ws.append([LABEL]); ws["A1"].font = Font(bold=True, color="C00000")
    ws.append(["Customer Name", "Mobile", "Area", "Udhaar on 31/10/2026", "Credit Limit"])
    for r in data["client_rows"]:
        ws.append(r)
    ws = wb.create_sheet("Stock")
    ws.append(["Item", "Unit", "Rate", "Cost", "In Stock", "Per Carton"])
    rng = random.Random(3)
    for it in ITEMS:
        ws.append([it[0], it[1], it[2], it[3], rng.randint(20, 400), it[4] or ""])
    wb.save(out / "al_noor_clients.xlsx")

    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Sales"
    ws.append([LABEL]); ws["A1"].font = Font(bold=True, color="C00000")
    ws.append(["Invoice No", "Date", "Customer", "Item", "Qty", "Unit", "Rate", "Amount", "Paid"])
    for r in data["orders"]:
        ws.append(r)
    wb.save(out / "al_noor_orders.xlsx")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for contact, msgs in data["chats"].items():
            lines = [f"{START.strftime('%d/%m/%Y')}, 8:00 am - Messages and calls are end-to-end encrypted. No one outside of this chat, not even WhatsApp, can read or listen to them.",
                     f"{START.strftime('%d/%m/%Y')}, 8:00 am - {OWNER}: [{LABEL}]"]
            for d, t, sender, text in msgs:
                lines.append(f"{d.strftime('%d/%m/%Y')}, {t} - {sender}: {text}")
            z.writestr(f"WhatsApp Chat with {contact}.txt", "\n".join(lines) + "\n")
    (out / "al_noor_whatsapp_chats.zip").write_bytes(buf.getvalue())
    (out / "answer_key.json").write_text(json.dumps(data["key"], indent=1), encoding="utf-8")
    (out / "README.md").write_text(
        f"# {LABEL}\n\nAl-Noor Traders full books, {data['key']['clients']} fictional clients. Generated by "
        f"`scripts/make_scale_data.py --clients {data['key']['clients']}` (seeded, deterministic).\n\n"
        "The 0399 mobile prefix is not allocated in Pakistan. `answer_key.json` lists what was planted: duplicate "
        "clients, deliveries that are only in WhatsApp (leakage), sheet-vs-chat mismatches, payments missing from the "
        "books and payment promises.\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clients", type=int, default=500)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    out = a.out or ROOT / f"al_noor_full_{a.clients}"
    data = build(a.clients)
    write(out, data)
    print(json.dumps(data["key"]["counts"]), "leakage", len(data["key"]["leakage"]), "mismatch", len(data["key"]["mismatch"]),
          "pay_missing", len(data["key"]["payments_missing_in_books"]), "promises", len(data["key"]["promises"]), "->", out)


if __name__ == "__main__":
    main()
