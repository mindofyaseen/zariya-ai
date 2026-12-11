"""SAMPLE DATA - fictional. Books of "Bilal Malik General Store" (a retailer in Shah Faisal, Karachi) for the Zariya Network demo.

Bilal is one of Al-Noor Traders' 500 customers (sample_data/al_noor_full_500: invoices INV-26-01097..01099, receipts
RCPT-26-00643..00645, chat "Bilal bhai Malik"). His own purchase book lines up with Al-Noor's books, with four
deliberate differences the network must find:
  1. 07/11: Al-Noor billed 2 darjan Colgate (Rs 4,560); Bilal never booked it            -> only in seller's books
  2. 26/11: Al-Noor sent 10 darjan Safeguard; Bilal wrote 8 (Rs 2,640 apart)              -> amount differs
  3. 03/12: Bilal booked 2 ctn Lipton from Al-Noor (Rs 9,000); Al-Noor has no such bill    -> only in buyer's books
  4. 25/11: Bilal wrote a Rs 10,000 payment to Al-Noor; Al-Noor has no such receipt        -> payment only in buyer's books
Bilal's own customers (walk-in udhaar) give his Dolibarr migration something real to load.
  python scripts/make_network_data.py  ->  sample_data/bilal_store_network/"""
from pathlib import Path

import openpyxl

OUT = Path(__file__).resolve().parents[1] / "sample_data" / "bilal_store_network"
LABEL = "SAMPLE DATA - fictional people and businesses"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Customers"
    ws.append([LABEL])
    ws.append(["Customer Name", "Mobile", "Area", "Udhaar"])
    for r in [("Naveed Sahab", "0399-4440001", "Gulshan Block 5", "3,200"), ("naveed sb", "03994440001", "gulshan", None),
              ("Shabana Baji", "0399-4440002", "Gulshan Block 6", "1.8k"), ("Tariq (Chai wala)", "0399 4440003", "Gulshan", "950"),
              ("Hamid Bhai", "0399-4440004", "Johar", "5,600"), ("Sana Tuition Centre", "0399-4440005", "Gulshan", None)]:
        ws.append(list(r))

    ws = wb.create_sheet("Stock")
    ws.append(["Item", "Unit", "Rate", "Cost", "In Stock"])
    for r in [("Dalda Ghee 5kg", "tin", "2,800", "2650", "9"), ("Surf Excel 1kg", "pcs", "780", "720", "14"),
              ("Lux Soap 98g", "pcs", "110", "96", "30"), ("Lipton Yellow Label 950g", "pcs", "420", "375", "18"),
              ("Super Basmati Rice", "kg", "410", "380", "35")]:
        ws.append(list(r))

    ws = wb.create_sheet("Sales")
    ws.append(["Date", "Party", "Item", "Qty", "Rate", "Amount", "Paid"])
    for r in [("01/12/2026", "Naveed Sahab", "Dalda Ghee 5kg", "1", "2800", "2800", "0"),
              ("02/12/2026", "Shabana Baji", "Surf Excel 1kg", "2", "780", "1560", "1000"),
              ("04/12/2026", "Hamid Bhai", "Super Basmati Rice", "10 kg", "410", "4100", None),
              ("06/12/2026", "Tariq (Chai wala)", "Lipton Yellow Label 950g", "3", "420", "1260", "1260"),
              ("08/12/2026", "naveed sb", "Lux Soap 98g", "6", "110", "660", "0")]:
        ws.append(list(r))

    ws = wb.create_sheet("Purchases")
    ws.append(["Date", "Supplier", "Item", "Qty", "Rate", "Amount", "Paid"])
    for r in [("06/11/2026", "Al-Noor Traders", "Olpers Milk 1L", "2 ctn", "3900", "7800", "4600"),
              ("06/11/2026", "Al-Noor Traders", "Dalda Ghee 5kg", "4", "2650", "10,600", None),
              ("06/11/2026", "Al Noor Traders", None, None, None, None, "5300"),
              ("13/11/2026", "Al-Noor Traders", None, None, None, None, "5,300"),
              ("21/11/2026", "Al-Noor Traders", None, None, None, None, "5300"),
              ("25/11/2026", "Al-Noor Traders", None, None, None, None, "10,000"),
              ("26/11/2026", "Al-Noor Traders", "Nestle Pure Life 1.5L", "1 ctn", "720", "720", "6400"),
              ("26/11/2026", "Al-Noor Traders", "Lux Soap 98g", "10 darjan", "1150", "11500", None),
              ("26/11/2026", "Al-Noor Traders", "Safeguard Soap 95g", "8 darjan", "1320", "10560", None),
              ("03/12/2026", "Al-Noor Traders", "Lipton Yellow Label 950g", "2 ctn", "4500", "9000", "0"),
              ("07/12/2026", "Gulshan Cash & Carry", "Lux Soap 98g", "4 darjan", "1150", "4600", "4600")]:
        ws.append(list(r))
    wb.save(OUT / "bilal_store_books.xlsx")
    (OUT / "README.md").write_text(
        "# SAMPLE DATA - fictional people and businesses\n\n" + (__doc__ or "").split("\n", 1)[1].rsplit("  python", 1)[0], encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
