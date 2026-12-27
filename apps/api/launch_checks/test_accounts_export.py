"""The accountant's monthly export: one CSV with payments, bills, deposits and expenses for a month."""
import csv
import io

from launch_checks.test_firestore_security import MONTH, V, World, _bill, a, b, fs, http  # noqa: F401 -- fixtures
from launch_checks.test_money import _collect, _rent


def _export(http, who, query):
    r = http.get(f"{V}/reports/accounts/export?{query}", headers=who)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    return list(csv.reader(io.StringIO(r.text)))


def _section(rows, title):
    i = next(i for i, r in enumerate(rows) if r and r[0] == title)
    end = next(j for j in range(i, len(rows)) if rows[j] and rows[j][0] == "Total")
    return rows[i + 1], rows[i + 2:end], rows[end]


def _money_month(http, a):
    res, _ = a.resident(name="Asha")
    assert _collect(http, a, res, _rent(http, a, res), 3000).status_code == 201
    bill = _bill(http, a, res, amount=500)
    assert _collect(http, a, res, bill["id"], 500).status_code == 201
    assert http.post(f"{V}/residents/{res['id']}/deposit", headers=a.owner, json={"amount": 5000}).status_code < 300
    r = http.post(V + "/expenses", headers=a.owner, json={"property_id": a.pg["id"], "title": "Plumber", "amount": 1200,
                                                        "category": "MAINTENANCE"})
    assert r.status_code == 201, r.text
    return res


def test_accounts_export_has_every_section_with_totals(http, a):
    _money_month(http, a)
    for query in (f"month={MONTH}&property_id={a.pg['id']}", f"month={MONTH}"):
        rows = _export(http, a.owner, query)
        head, paid, total = _section(rows, "Payments received")
        assert "UTR / reference" in head and len(paid) == 2
        assert sorted(r[4] for r in paid) == ["ELECTRICITY", "RENT"]
        assert total[-1] == "3500.00"
        assert all(len(r[0]) == 10 and r[0][2] == "-" and r[0][6:] == MONTH[:4] for r in paid)  # DD-MM-YYYY
        _, bills, total = _section(rows, "Bills raised")
        rent = next(r for r in bills if r[0] == "RENT")
        assert rent[5:] == ["8000.00", "3000.00", "5000.00"]
        assert total[5:] == ["8500.00", "3500.00", "5000.00"]
        _, deps, total = _section(rows, "Deposits (money out is negative)")
        assert deps[0][4] == "Received" and total[-1] == "5000.00"
        _, spent, total = _section(rows, "Expenses")
        assert spent[0][2] == "MAINTENANCE" and total[-1] == "1200.00"


def test_accounts_export_for_another_month_is_empty(http, a):
    _money_month(http, a)
    rows = _export(http, a.owner, "month=2020-01")
    for title in ("Payments received", "Bills raised", "Deposits (money out is negative)", "Expenses"):
        _, body, total = _section(rows, title)
        assert body == [] and "0.00" in total, title


def test_accounts_export_needs_a_valid_month(http, a):
    assert http.get(f"{V}/reports/accounts/export", headers=a.owner).status_code == 422
    assert http.get(f"{V}/reports/accounts/export?month=2026-13", headers=a.owner).status_code == 422


def test_accounts_export_text_cannot_run_as_a_formula(http, a):
    res, _ = a.resident(name="=HYPERLINK(\"x\")")
    assert _collect(http, a, res, _rent(http, a, res), 1000).status_code == 201
    _, paid, _ = _section(_export(http, a.owner, f"month={MONTH}"), "Payments received")
    assert paid[0][2].startswith("'=")


def test_another_companys_owner_gets_nothing(http, a, b):
    _money_month(http, a)
    r = http.get(f"{V}/reports/accounts/export?month={MONTH}&property_id={a.pg['id']}", headers=b.owner)
    assert r.status_code in (403, 404), r.text
    rows = _export(http, b.owner, f"month={MONTH}")
    for title in ("Payments received", "Bills raised", "Deposits (money out is negative)", "Expenses"):
        assert _section(rows, title)[1] == [], title
    assert "Asha" not in str(rows) and "Plumber" not in str(rows)


def test_resident_cannot_download_the_accounts(http, a):
    _, me = a.resident()
    assert http.get(f"{V}/reports/accounts/export?month={MONTH}", headers=me).status_code == 403
