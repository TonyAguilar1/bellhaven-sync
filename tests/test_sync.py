"""Run with: python3 -m unittest discover tests"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import config, matcher, pipeline, scraper, store, writeback  # noqa: E401,E402

BH, OLD = "P-BELL", "P-OLD"


def acct(id, name, parent=BH, street="1 Main St", city="Lima", state="OH", zip="45801", rev=0, ar=0, **kw):
    return {"account_id": id, "name": name, "parent_id": parent,
            "parent_name": {BH: config.PARENT_NAME, OLD: "Old Co (Parent Account)"}.get(parent, ""),
            "billing_street": street, "billing_city": city, "billing_state": state, "billing_zip": zip,
            "care_type": "Assisted Living", "status": "Active", "phone": "", "lifetime_revenue": rev,
            "outstanding_ar": ar, "chow_current_account": "", "duplicate_of_account": "", "note": "", **kw}


def loc(name="Bellhaven of Lima", street="1 Main Street", city="Lima", state="OH", zip="45801"):
    return {"slug": "x", "url": "http://site/x", "name": name, "street": street, "city": city, "state": state,
            "zip": zip, "care": ["Assisted Living"], "administrator": "Pat Doe", "phone": "", "in_directory": True}


class FakeCRM:
    def __init__(self, *accounts, contacts=()):
        parents = [acct(BH, config.PARENT_NAME, "", ""), acct(OLD, "Old Co (Parent Account)", "", "")]
        self.db = {a["account_id"]: copy.deepcopy(a) for a in [*parents, *accounts]}
        self.people, self.writes, self.fail_patch = list(contacts), [], False

    def accounts(self): return copy.deepcopy(list(self.db.values()))
    def contacts(self): return self.people
    def get(self, i): return copy.deepcopy(self.db[i])

    def update(self, i, changes):
        if self.fail_patch:
            raise RuntimeError("network down")
        self.writes.append(("patch", i, changes))
        self.db[i].update(changes)
        return self.get(i)

    def create(self, body):
        i = f"NEW{len(self.db)}"
        self.writes.append(("create", i, body))
        self.db[i] = {**acct(i, "", ""), **body}
        self.db[i]["parent_name"] = self.db[body["parent_id"]]["name"]
        return self.get(i)


class Case(unittest.TestCase):
    def go(self, crm, locations=None):
        self.db = getattr(self, "db", None) or store.connect(":memory:")
        self.addCleanup(self.db.close)
        pipeline.run(self.db, crm, locations or [loc()])
        return store.listing(self.db, "pending", "failed")


class Matching(Case):
    def test_clean_match_proposes_nothing(self):
        self.assertEqual(self.go(FakeCRM(acct("A", "Bellhaven of Lima"))), [])

    def test_same_building_with_old_name_is_renamed(self):
        p, = self.go(FakeCRM(acct("A", "Sunny Acres")))
        self.assertEqual((p["kind"], p["steps"][0]["changes"]["name"]), ("fix", "Bellhaven of Lima"))

    def test_same_name_in_another_state_is_not_a_match(self):
        p, = self.go(FakeCRM(acct("A", "Bellhaven of Lima", OLD, state="CO", zip="80903", city="Denver")))
        self.assertEqual(p["kind"], "create")

    def test_po_box_is_replaced_by_street_address(self):
        p, = self.go(FakeCRM(acct("A", "Bellhaven of Lima", street="PO Box 5")))
        self.assertEqual(p["steps"][0]["changes"], {"billing_street": "1 Main Street"})

    def test_duplicate_keeps_the_account_with_the_website_administrator(self):
        people = [{"account_id": "B", "name": "Pat Doe", "is_active": True}]
        p, = self.go(FakeCRM(acct("A", "Bellhaven of Lima"), acct("B", "Bellhaven of Lima"), contacts=people))
        self.assertEqual((p["steps"][0]["id"], p["steps"][0]["changes"]["duplicate_of_account"]), ("A", "B"))

    def test_missing_from_website_is_flagged(self):
        p, = self.go(FakeCRM(acct("A", "Bellhaven of Lima"), acct("Z", "Bellhaven of Niles", street="9 Elm", city="Niles")))
        self.assertEqual((p["kind"], p["steps"][0]["changes"]["status"]), ("missing", "Needs Review"))


class BillingSOP(Case):
    def test_revenue_and_ar_creates_new_account_and_leaves_old_one_alone(self):
        crm = FakeCRM(acct("A", "Bellhaven of Lima", OLD, rev=500, ar=10))
        before = crm.get("A")
        p, = self.go(crm)
        writeback.approve(self.db, crm, p["id"])
        new = crm.db["A"]["chow_current_account"]
        self.assertEqual(crm.db[new]["parent_id"], BH)
        self.assertEqual({**before, "chow_current_account": new}, crm.db["A"])

    def test_only_revenue_or_only_ar_is_reparented_directly(self):
        for rev, ar in ((500, 0), (0, 10)):
            self.db = None
            p, = self.go(FakeCRM(acct("A", "Bellhaven of Lima", OLD, rev=rev, ar=ar)))
            self.assertEqual((p["kind"], p["steps"][0]["changes"]["parent_id"]), ("reparent", BH))

    def test_left_bellhaven_with_open_ar_links_to_existing_new_owner(self):
        crm = FakeCRM(acct("A", "Bellhaven of Lima"), acct("S", "Bellhaven of X", street="9 Elm", rev=5, ar=5),
                      acct("T", "Old Co of X", OLD, street="9 Elm"))
        p, = self.go(crm)
        self.assertEqual(p["steps"], [{"op": "patch", "id": "S", "changes": {"chow_current_account": "T"}}])

    def test_new_ar_after_proposal_blocks_the_write(self):
        crm = FakeCRM(acct("A", "Bellhaven of Lima", OLD, rev=500))
        p, = self.go(crm)
        crm.db["A"]["outstanding_ar"] = 99
        with self.assertRaises(writeback.Refused):
            writeback.approve(self.db, crm, p["id"])
        self.assertEqual(crm.writes, [])


class Reruns(Case):
    def test_pipeline_never_writes_and_does_not_queue_twice(self):
        crm = FakeCRM(acct("A", "Sunny Acres"))
        self.go(crm)
        self.assertEqual(len(self.go(crm)), 1)
        self.assertEqual(crm.writes, [])

    def test_rejected_item_does_not_come_back(self):
        crm = FakeCRM(acct("A", "Sunny Acres"))
        p, = self.go(crm)
        writeback.reject(self.db, p["id"], "no")
        self.assertEqual(self.go(crm), [])

    def test_approved_work_stays_done_even_if_the_database_is_lost(self):
        crm = FakeCRM(acct("A", "Bellhaven of Lima", OLD, rev=500, ar=10))
        p, = self.go(crm)
        writeback.approve(self.db, crm, p["id"])
        self.db = None
        self.assertEqual(self.go(crm), [])

    def test_retry_after_half_finished_change_does_not_create_twice(self):
        crm = FakeCRM(acct("A", "Bellhaven of Lima", OLD, rev=500, ar=10))
        p, = self.go(crm)
        crm.fail_patch = True
        with self.assertRaises(RuntimeError):
            writeback.approve(self.db, crm, p["id"])
        crm.fail_patch = False
        writeback.approve(self.db, crm, p["id"])
        self.assertEqual([w[0] for w in crm.writes], ["create", "patch"])

    def test_sudden_drop_in_locations_stops_the_run(self):
        crm = FakeCRM(acct("A", "Bellhaven of Lima"))
        self.go(crm, [loc() for _ in range(10)])
        with self.assertRaises(RuntimeError):
            pipeline.run(self.db, crm, [loc()])


class Scraper(unittest.TestCase):
    def test_detail_page(self):
        page = ("<h1>A &amp; B</h1><dl><dt>Address</dt><dd>1 Main St<br>Lima, OH 45801</dd><dt>Care Offerings</dt>"
                "<dd><span class=badge>Assisted Living</span><span class=badge>Memory Support</span></dd></dl>")
        d = scraper.parse_detail(page, "a")
        self.assertEqual((d["name"], d["street"], d["zip"], d["care"]),
                         ("A & B", "1 Main St", "45801", ["Assisted Living", "Memory Support"]))


if __name__ == "__main__":
    unittest.main()
