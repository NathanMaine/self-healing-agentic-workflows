"""Add up the orders per customer. Usage: python3 make_report.py ORDERS_CSV REPORT_TXT"""
import csv
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation

source, target = sys.argv[1:]
totals = defaultdict(Decimal)
with open(source, newline="", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        try:
            totals[row["customer"]] += Decimal(row["amount"])
        except InvalidOperation:
            sys.exit(f"order {row['order']}: {row['amount']!r} is not an amount")
with open(target, "w", encoding="utf-8") as f:
    for customer, total in sorted(totals.items()):
        f.write(f"{customer:10}{total:>10}\n")
    f.write(f"{'Total':10}{sum(totals.values()):>10}\n")
