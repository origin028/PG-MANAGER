"""The monthly Finance screen shows the money collected this month, for one home and for all of them."""
from launch_checks.test_firestore_security import MONTH, V, World, a, b, fs, http  # noqa: F401 -- fixtures
from launch_checks.test_money import _collect, _rent


def _finance(http, a, query):
    r = http.get(f"{V}/reports/finance?{query}", headers=a.owner)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    return d.get("current") or d.get("summary") or d


def test_cash_collected_this_month_shows_on_the_finance_screen(http, a):
    res, _ = a.resident()
    assert _collect(http, a, res, _rent(http, a, res), 4000).status_code == 201
    for query in (f"month={MONTH}&property_id={a.pg['id']}", f"property_id={a.pg['id']}", f"month={MONTH}", ""):
        d = _finance(http, a, query)
        assert d["collected"] == 4000 and d["payment_count"] == 1, (query, d)


def test_finance_screen_seen_before_a_payment_shows_it_afterwards(http, a):
    res, _ = a.resident()
    q = f"month={MONTH}&months=3&property_id={a.pg['id']}"
    assert _finance(http, a, q)["collected"] == 0
    assert _collect(http, a, res, _rent(http, a, res), 4000).status_code == 201
    r = http.post(V + "/expenses", headers=a.owner, json={"property_id": a.pg["id"], "title": "Plumber", "amount": 1200,
                                                        "category": "MAINTENANCE"})
    assert r.status_code == 201, r.text
    d = _finance(http, a, q)
    assert d["collected"] == 4000 and d["payment_count"] == 1 and d["spent"] == 1200, d
