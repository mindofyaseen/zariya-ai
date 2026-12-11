# SAMPLE DATA - fictional people and businesses


Bilal is one of Al-Noor Traders' 500 customers (sample_data/al_noor_full_500: invoices INV-26-01097..01099, receipts
RCPT-26-00643..00645, chat "Bilal bhai Malik"). His own purchase book lines up with Al-Noor's books, with four
deliberate differences the network must find:
  1. 07/11: Al-Noor billed 2 darjan Colgate (Rs 4,560); Bilal never booked it            -> only in seller's books
  2. 26/11: Al-Noor sent 10 darjan Safeguard; Bilal wrote 8 (Rs 2,640 apart)              -> amount differs
  3. 03/12: Bilal booked 2 ctn Lipton from Al-Noor (Rs 9,000); Al-Noor has no such bill    -> only in buyer's books
  4. 25/11: Bilal wrote a Rs 10,000 payment to Al-Noor; Al-Noor has no such receipt        -> payment only in buyer's books
Bilal's own customers (walk-in udhaar) give his Dolibarr migration something real to load.
