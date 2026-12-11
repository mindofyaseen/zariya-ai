from zariya import config
from zariya.extract.events import events_to_dataset
from zariya.parsers.photo import parchi_events


def setup_module():
    config.OWN_BUSINESS_NAMES[:] = ["Al-Noor Traders"]


def test_sale_parchi_with_partial_payment():
    ev = parchi_events(["Parchi 22/11/26", "Bilal General Store", "Dalda ghee 5kg 5 X 2650", "Surf excel 1kg 12 X 720", "jama 10,000"], "other")
    assert len(ev) == 1 and ev[0]["kind"] == "sale" and ev[0]["party"] == "Bilal General Store"
    assert [(l["item"], l["qty"]) for l in ev[0]["lines"]] == [("Dalda ghee 5kg", "5"), ("Surf excel 1kg", "12")]
    ds = events_to_dataset(ev, {}, "photo", "p.png")
    assert ds.sales[0].total == 5 * 2650 + 12 * 720 and ds.sales[0].paid == 10000


def test_own_letterhead_is_a_sale_and_total_line_is_not_a_doc():
    ev = parchi_events(["Al-Noor Traders - 21/11/26", "Rashid bhai (Saddarr)", "Lipton 950g 2 ctn x 4500", "Total 11,300 udhaar"], "purchase_bill")
    assert len(ev) == 1 and ev[0]["kind"] == "sale" and ev[0]["party"] == "Rashid bhai" and ev[0]["paid"] == "0"


def test_bill_addressed_to_us_is_a_purchase():
    ev = parchi_events(["Mehran Distributors - Bill", "Date 23/11/26 To: Al-Noor Traders", "Tapal Danedar 950g 5 ctn @ 3950"], "other")
    assert ev[0]["kind"] == "purchase" and ev[0]["party"] == "Mehran Distributors"


def test_no_items_falls_back():
    assert parchi_events(["hello", "kal milte hain"], "other") == []


def test_cash_with_sale_not_double_counted():
    events = [{"kind": "sale", "party": "Rashid", "lines": [{"item": "Dalda", "qty": "10", "rate": "2650"}], "paid": "2000", "source_line": 1, "confidence": 0.9},
              {"kind": "payment_in", "party": "Rashid", "amount": "2,000", "source_line": 1, "confidence": 0.9}]
    ds = events_to_dataset(events, {}, "chat", "c")
    assert len(ds.sales) == 1 and ds.sales[0].paid == 2000 and not ds.payments
