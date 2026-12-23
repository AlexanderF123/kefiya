# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

""""Alles abrufen" and "Girokonten abrufen" (18.12.2026).

Everything: every access, loans, guarantees and depots included, whatever
their exclusion or rhythm. Current accounts: the bookings, the balance and
the forecast, for a fast fetch of what matters.
"""

import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(os.path.dirname(HERE))


def _read(*parts):
    with open(os.path.join(APP, *parts), encoding="utf-8") as handle:
        return handle.read()


class TestTheServer(unittest.TestCase):

    def setUp(self):
        self.client = _read("utils", "client.py")

    def test_everything_skips_the_rhythm_not_the_exclusion(self):
        """20.12.2026: every excluded access was a closed account or a repaid
        loan, and "Alles abrufen" reported each as a failure. Excluded stays
        excluded; "Alles" reaches only past the fetch rhythm."""
        groups = self.client.split("def get_fetch_groups(")[1].split(
            "\ndef ")[0]
        self.assertIn('if row.get("skip_fetch"):\n            continue',
                      groups)
        self.assertNotIn('if row.get("skip_fetch") and not everything:',
                         groups)
        self.assertIn("if not everything and not fetch_rhythm.due_now(row):",
                      groups)
        fetch = self.client.split("def fetch_all(")[1].split("\ndef ")[0]
        self.assertIn("excluded = frappe.db.get_value(\n"
                      '            "Kefiya Login", kefiya_login,'
                      ' "skip_fetch")', fetch)
        self.assertNotIn("not cint(include_all) and", fetch)

    def test_a_closed_account_is_never_fetched(self):
        """18.12.2026: two loans paid off long ago turned up in "Alles
        abrufen". A disabled Bank Account is left out of every run."""
        groups = self.client.split("def get_fetch_groups(")[1].split(
            "\ndef ")[0]
        self.assertLess(groups.index('if row.get("bank_account") in closed:'),
                        groups.index('if row.get("skip_fetch"):'))
        fetch = self.client.split("def fetch_all(")[1].split("\ndef ")[0]
        self.assertIn("if bank_account_closed or excluded:", fetch)

    def test_the_options_reach_the_worker(self):
        start = self.client.split("def start_fetch_group(")[1].split(
            "\ndef ")[0]
        self.assertIn("scope=_fetch_scope(scope),", start)
        self.assertIn("include_all=cint(include_all),", start)

    def test_transactions_bring_the_forecast(self):
        """23.12.2026: "Girokonten abrufen" stopped after the balance, and
        no current account got its pending entries, dated transfers or
        standing orders from it."""
        extras = self.client.split("def fetch_extras(")[1].split("\ndef ")[0]
        self.assertEqual(extras.count("if payments_only:"), 1)
        stop = extras.index("if payments_only:")
        for read in ("balance", "pending", "planned", "scheduled_transfers",
                     "standing_orders", "stages"):
            self.assertLess(extras.index(
                'summary["{0}"] = _optional_fetch('.format(read)), stop, read)
        for read in ("holdings", "depots", "statements", "credit_card",
                     "transfer_limit", "capabilities"):
            self.assertGreater(extras.index(
                'summary["{0}"] = _optional_fetch('.format(read)), stop, read)


class TestTheBrowser(unittest.TestCase):

    def test_the_log_leaves_out_what_was_not_asked(self):
        """"Nothing delivered" says the bank was asked. The forecast is
        asked for and must never be on this list."""
        source = _read("public", "js", "controllers", "fetch_log.js")
        listed = source.split('x.scope === "transactions"')[1].split(";")[0]
        for name in ("holdings", "statements", "credit_card",
                     "transfer_limit"):
            self.assertIn('"%s"' % name, listed)
        for name in ("pending_transactions", "scheduled_transfers",
                     "standing_orders", "scheduled_debits", "balance"):
            self.assertNotIn(name, listed)

    def test_bank_refresh_passes_them_on(self):
        source = _read("public", "js", "controllers", "bank_refresh.js")
        self.assertIn("args: { include_all: options.everything ? 1 : 0 },",
                      source)
        self.assertIn("run.options.everything) ? 1 : 0 },", source)
        self.assertIn("scope: (run && run.options && run.options.scope)",
                      source)


if __name__ == "__main__":
    unittest.main()
