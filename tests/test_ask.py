from datetime import date
from zariya.ask import keyword_route, numbers_ok, resolve_dates


def test_dates():
    r = resolve_dates("is mahine ki sale", date(2026, 12, 11))
    assert r["date_from"] == "2026-12-01"


def test_route():
    assert keyword_route("sab se zyada udhaar kis ka hai", date(2026, 12, 11))[0] == "top_receivables"
    assert keyword_route("stock kitna bacha hai", date(2026, 12, 11))[0] == "stock"


def test_numbers_guard():
    res = {"rows": [{"name": "Rashid", "amount": 12500}], "total": 12500}
    assert numbers_ok("Rashid ka udhaar Rs 12,500 hai", res)
    assert not numbers_ok("Rashid ka udhaar Rs 99,999 hai", res)
