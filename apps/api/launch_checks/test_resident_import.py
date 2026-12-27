"""T7: owner moves existing residents onto the app from a spreadsheet, on the same in-memory Firestore as
test_firestore_security.py. Names, phones and emails are made up.

    cd apps/api
    .venv/bin/pytest launch_checks/test_resident_import.py -v
"""
from datetime import datetime, timezone

from launch_checks.test_firestore_security import V, a, b, fs, http  # noqa: F401 -- fixtures

HEAD = "full_name,phone,email,room_number,bed_number,monthly_rent,security_deposit,check_in_date,rent_due_day\n"
GOOD = HEAD + ("Ravi Test,9876511111,ravi@example.com,101,B,8000,10000,01-04-2024,7\n"
               "Meena Test,+91 98765 22222,,101,,7500,,2024-05-15,\n"
               "Arun Test,9876533333,arun@example.com,101,,9000,5000,15/06/2024,\n")


def _post(http, a, path, text, **kw):
    return http.post(f"{V}/residents/import{path}", headers=a.owner, json={"property_id": a.pg["id"], "csv": text, **kw})


def _mine(a):
    return {r["phone"]: r for r in a.repo.list_residents(a.pg["id"])}


def test_a_good_file_is_checked_then_imported_like_hand_added_residents(http, a, fs):
    from app.firestore_db import repo, summaries

    summaries.rebuild_summaries(a.co["id"], apply=True)
    a.resident(phone="9876500001", bed=0)  # one added by hand, for comparison
    r = _post(http, a, "/check", GOOD)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert (d["ok"], d["error"], d["can_import"]) == (3, 0, True), d
    assert [x["bed_number"] for x in d["rows"]] == ["B", "C", "D"]
    assert len(_mine(a)) == 1, "checking must not write"

    r = _post(http, a, "", GOOD, kyc_deadline_days=30)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["imported"] == 3 and r.json()["data"]["invites"] == 2
    got = _mine(a)
    ravi, meena = got["9876511111"], got["9876522222"]
    assert ravi["status"] == "ACTIVE" and ravi["bed_number"] == "B" and ravi["rent_due_day"] == 7
    assert ravi["check_in_date"] == "2024-04-01" and ravi["security_deposit"] == 10000 and ravi["monthly_rent"] == 8000
    assert meena["email"] is None and meena["rent_due_day"] == 5 and meena["security_deposit"] == 0
    days = (datetime.fromisoformat(ravi["kyc_due_at"]) - datetime.now(timezone.utc)).days
    assert 29 <= days <= 30
    assert all(b["status"] == "OCCUPIED" for b in a.repo.list_beds_by_room(a.room["id"]))
    assert repo.find_login("9876511111") == {"user_id": ravi["user_id"]}
    assert set(ravi) - set(got["9876500001"]) <= {"import_key", "deposit_ledger_started"}, "same shape as a hand-added resident"
    # The dashboard figures agree with the records.
    assert summaries.rebuild_property(repo.get_property(a.pg["id"]), apply=False)["mismatched_fields"] == 0
    assert repo.homes_overview(a.co["id"]) == repo.homes_overview_slow(a.co["id"])
    # The imported resident can be signed in as soon as they set a password.
    a.repo.link_resident_login(ravi["id"], "Private-Pass-7")
    a.login("9876511111", "Private-Pass-7")


def test_one_bad_row_blocks_the_whole_file(http, a):
    bad = GOOD + ("Bad Phone,12345,,101,,8000,,01-04-2024,\n"
                  "Twice,9876511111,,101,,8000,,01-04-2024,\n"
                  "No Room,9876544444,,999,,8000,,01-04-2024,\n"
                  "Bad Date,9876555555,,101,,8000,,31-02-2024,\n"
                  "Bad Rent,9876566666,,101,,abc,,01-04-2024,\n")
    d = _post(http, a, "/check", bad).json()["data"]
    assert d["can_import"] is False and d["error"] == 5
    errors = {x["row"]: " ".join(x["errors"]) for x in d["rows"] if x["errors"]}
    assert "10 digits" in errors[5] and "row 2" in errors[6] and "no room 999" in errors[7]
    assert "Joining date" in errors[8] and "rent" in errors[9].lower()
    r = _post(http, a, "", bad)
    assert r.status_code == 400 and "nothing was imported" in r.text
    assert _mine(a) == {}
    # A full room is a row problem too.
    full = HEAD + "".join(f"P{i} Test,98765{i:05d},,101,,8000,,01-04-2024,\n" for i in range(10, 15))
    d = _post(http, a, "/check", full).json()["data"]
    assert d["error"] == 1 and "no free bed" in d["rows"][-1]["errors"][0]


def test_a_number_already_registered_is_refused(http, a):
    a.resident(phone="9876522222", bed=0)
    d = _post(http, a, "/check", GOOD).json()["data"]
    assert d["error"] == 1 and "already registered" in d["rows"][1]["errors"][0]


def test_sending_the_same_file_again_adds_nobody_twice(http, a):
    assert _post(http, a, "", GOOD).json()["data"]["imported"] == 3
    again = _post(http, a, "", GOOD)
    assert again.status_code == 200, again.text
    assert again.json()["data"]["imported"] == 0 and again.json()["data"]["skipped"] == 3
    assert len(_mine(a)) == 3


def test_an_import_that_stopped_half_way_can_be_finished(http, a, monkeypatch):
    from app.firestore_db import resident_import

    monkeypatch.setattr(resident_import, "BATCH", 1)
    real, calls = resident_import.repo.plan_onboard, []

    def flaky(txn, new, actor=None):
        calls.append(1)
        if len(calls) == 2:
            raise resident_import.BadRequestError("That bed was just taken.")
        return real(txn, new, actor)

    monkeypatch.setattr(resident_import.repo, "plan_onboard", flaky)
    r = _post(http, a, "", GOOD)
    assert r.status_code == 400 and "1 of 3 residents were added" in r.text
    assert len(_mine(a)) == 1
    r = _post(http, a, "", GOOD)
    assert r.status_code == 200 and r.json()["data"]["imported"] == 2 and r.json()["data"]["skipped"] == 1
    assert len(_mine(a)) == 3


def test_no_kyc_deadline_for_people_checked_on_paper(http, a):
    assert _post(http, a, "", GOOD, no_kyc_deadline=True).status_code == 200
    r = next(iter(_mine(a).values()))
    assert r["kyc_due_at"] is None


def test_another_company_cannot_check_or_import_into_this_pg(http, a, b):
    for path in ("/check", ""):
        r = http.post(f"{V}/residents/import{path}", headers=b.owner, json={"property_id": a.pg["id"], "csv": GOOD})
        assert r.status_code == 404, r.text
    assert http.get(f"{V}/residents/import/template?property_id={a.pg['id']}", headers=b.owner).status_code == 404
    assert _mine(a) == {}


def test_template_downloads_and_passes_its_own_check(http, a):
    r = http.get(f"{V}/residents/import/template?property_id={a.pg['id']}", headers=a.owner)
    assert r.status_code == 200 and r.text.startswith("full_name,phone")
    assert _post(http, a, "/check", r.text).json()["data"]["ok"] == 2
