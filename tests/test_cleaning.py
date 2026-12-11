from zariya.canonical import Dataset, Provenance
from zariya.cleaning.normalize import normalize_phone, parse_number, parse_qty_unit, parse_date, mask_phone
from zariya.cleaning.resolver import Resolver

P = Provenance("excel", "t.xlsx", "A1", "x")


def test_numbers():
    assert parse_number("Rs. 1,250") == 1250
    assert parse_number("12,500/-") == 12500
    assert parse_number("abc") is None


def test_qty_unit():
    q, u = parse_qty_unit("10 ctn")
    assert q == 10 and u


def test_phone():
    assert normalize_phone("0300-1234567") == "+923001234567"
    assert "1234567" not in mask_phone("+923001234567")


def test_date():
    assert parse_date("05/12/2026") == "2026-12-05"


def test_party_merge_generic_words():
    ds = Dataset(); r = Resolver(ds)
    a = r.party("Bilal General Store", P)
    b = r.party("Bilal Store", P)
    assert a.id == b.id
    c = r.party("Haji Akram & Sons", P)
    d = r.party("Akram", P)
    assert c.id == d.id
    assert len(ds.parties) == 2


def test_distinct_parties_not_merged():
    ds = Dataset(); r = Resolver(ds)
    assert r.party("Rashid Kiryana", P).id != r.party("Bilal General Store", P).id
