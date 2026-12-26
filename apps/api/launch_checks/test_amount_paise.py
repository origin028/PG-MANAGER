"""Money typed in is whole paise: an amount with more than 2 decimals is refused, never silently rounded."""
from datetime import date

from launch_checks.test_firestore_security import V, World, a, b, fs, http  # noqa: F401 -- fixtures
from launch_checks.test_money import _collect, _rent


def _bill(http, a, res, amount):
    return http.post(V + "/invoices", headers=a.owner, json={"property_id": a.pg["id"], "resident_id": res["id"],
                     "invoice_type": "ELECTRICITY", "amount": amount, "due_date": date.today().isoformat()})


def test_bills_and_payments_refuse_fractions_of_a_paisa(http, a):
    res, _ = a.resident()
    assert _bill(http, a, res, 10.009).status_code == 422
    assert _collect(http, a, res, _rent(http, a, res), 100.005).status_code == 422
    assert _bill(http, a, res, 10.5).status_code == 201
    assert _bill(http, a, res, 750).status_code == 201
    assert _collect(http, a, res, _rent(http, a, res), 100.25).status_code == 201
