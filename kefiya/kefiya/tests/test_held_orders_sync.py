# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Die Terminliste der Bank ist massgeblich fuer "Bei der Bank".

21.12.2026: zwei Auftraege ueber 10.000 und 24.000 EUR standen "Bei der
Bank", die die Bank laengst geloescht hatte. Jetzt storniert der Abruf, was
aus ihrer Liste verschwunden ist -- nur bei eindeutigem Befund.
"""

import datetime
import os
import unittest

from kefiya.utils import held_orders_sync as sync

HIER = os.path.dirname(os.path.abspath(__file__))
NOW = datetime.datetime(2026, 12, 21, 12, 0)
LONG_AGO = NOW - datetime.timedelta(days=5)
IBAN = "DE89370400440532013000"
OTHER = "DE02120300000000202051"


def _order(name, day="2026-12-30", amount=100.0, iban=IBAN, task=None,
           modified=LONG_AGO, rows=None):
    return {"name": name, "execution_date": day, "bank_task_id": task,
            "modified": modified,
            "rows": rows or [{"amount": amount, "recipient_iban": iban}]}


def _listed(day="2026-12-30", amount=100.0, iban=IBAN, task="T1"):
    return {"planned_date": day, "amount": amount,
            "counterparty_iban": iban, "task_id": task}


class TestPlan(unittest.TestCase):

    def test_gone_from_the_list_is_cancelled(self):
        self.assertEqual(sync.plan([_order("A")], [], NOW)["cancel"], ["A"])

    def test_found_stays_and_gets_the_task_id(self):
        result = sync.plan([_order("A")], [_listed()], NOW)
        self.assertEqual(result["cancel"], [])
        self.assertEqual(result["kept"], ["A"])
        self.assertEqual(result["link"], {"A": "T1"})

    def test_by_task_id_where_it_has_one(self):
        self.assertEqual(sync.plan([_order("A", task="T1")],
                                   [_listed(task="T9")], NOW)["cancel"],
                         ["A"])
        self.assertEqual(sync.plan([_order("A", task="T1")],
                                   [_listed(amount=5, task="T1")],
                                   NOW)["cancel"], [])

    def test_due_today_or_earlier_is_executed_not_deleted(self):
        for day in ("2026-12-21", "2026-12-20"):
            self.assertEqual(
                sync.plan([_order("A", day=day)], [], NOW)["cancel"], [])

    def test_just_sent_is_left_alone(self):
        fresh = NOW - datetime.timedelta(minutes=5)
        self.assertEqual(
            sync.plan([_order("A", modified=fresh)], [], NOW)["cancel"], [])

    def test_two_equal_orders_need_two_entries(self):
        held = [_order("A"), _order("B")]
        result = sync.plan(held, [_listed()], NOW)
        self.assertEqual(result["kept"], ["A"])
        self.assertEqual(result["cancel"], ["B"])

    def test_partly_listed_is_left_alone(self):
        rows = [{"amount": 100.0, "recipient_iban": IBAN},
                {"amount": 50.0, "recipient_iban": OTHER}]
        result = sync.plan([_order("A", rows=rows)], [_listed()], NOW)
        self.assertEqual(result["cancel"], [])
        self.assertEqual(result["kept"], [])

    def test_other_amount_or_date_is_another_order(self):
        self.assertEqual(sync.plan([_order("A")],
                                   [_listed(amount=100.01)], NOW)["cancel"],
                         ["A"])
        self.assertEqual(sync.plan([_order("A")],
                                   [_listed(day="2026-12-31")],
                                   NOW)["cancel"], ["A"])

    def test_without_amount_or_iban_nothing_is_decided(self):
        rows = [{"amount": None, "recipient_iban": IBAN}]
        self.assertEqual(sync.plan([_order("A", rows=rows)], [],
                                   NOW)["cancel"], [])


class TestWiring(unittest.TestCase):

    def test_only_after_the_list_was_read(self):
        with open(os.path.join(HIER, "..", "..", "utils", "client.py"),
                  encoding="utf-8") as handle:
            client = handle.read()
        body = client.split("def _fetch_scheduled_transfers():")[1]
        body = body.split("summary[\"scheduled_transfers\"]")[0]
        self.assertLess(
            body.index("get_fints_scheduled_transfers()"),
            body.index("held_orders_sync.apply("))

    def test_cancel_is_the_documents_own(self):
        with open(os.path.join(HIER, "..", "..", "utils",
                               "held_orders_sync.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("doc.cancel()", source)
        self.assertIn('"status": "Scheduled at Bank"', source)
