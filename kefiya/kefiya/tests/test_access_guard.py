# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""A send and a fetch never side by side on one bank access.

Measured on 16.12.2026: an instant transfer waited for its release in the
banking app while a fetch ran on a sibling account of the same access. The
bank answered the release with "9800 Dialog abgebrochen / 9010 Dialog-ID
nicht gueltig" -- once the order was not executed, once it was executed and
kefiya could not tell.

Run against a small stand-in for frappe, plus source checks that the send
paths and the fetch paths ask before they talk to the bank.
"""

import datetime
import pathlib
import types
import unittest

from kefiya.kefiya.tests.module_isolation import load_against

ROOT = pathlib.Path(__file__).resolve().parents[2]


class _Cache:
    def __init__(self):
        self.data = {}
        self.ttl = {}

    def make_key(self, key):
        return key

    def set(self, key, value, ex=None, nx=False):
        self.data[key] = value
        self.ttl[key] = ex
        return True

    def get(self, key):
        return self.data.get(key)

    def set_value(self, key, value, expires_in_sec=None):
        self.data[key] = value
        self.ttl[key] = expires_in_sec

    def get_value(self, key):
        return self.data.get(key)

    def delete_value(self, key):
        self.data.pop(key, None)


NOW = datetime.datetime(2026, 12, 22, 12, 46, 55)


def _fake_utils():
    utils = types.ModuleType("frappe.utils")
    utils.now_datetime = lambda: NOW
    utils.add_to_date = lambda when, minutes=0: when + datetime.timedelta(
        minutes=minutes)
    return utils


def _fake_frappe(cache, logins):
    frappe = types.ModuleType("frappe")
    frappe._ = lambda s: s

    def get_value(doctype, name, fields):
        row = logins.get(name)
        if row is None:
            return None
        return tuple(row.get(f) for f in fields)

    frappe.db = types.SimpleNamespace(get_value=get_value)
    def get_all(doctype, filters=None, pluck=None, fields=None,
                order_by=None):
        since = (filters.get("tan_state_updated") or (None, None))[1]
        rows = [dict(r, name=n) for n, r in logins.items()
                if r["blz"] == filters["blz"]
                and r["fints_login"] == filters["fints_login"]
                and (since is None
                     or (r.get("tan_state_updated") or NOW.min) >= since)]
        if pluck:
            return [r[pluck] for r in rows]
        return rows

    frappe.get_all = get_all
    frappe.cache = lambda: cache
    frappe.utils = _fake_utils()
    return frappe


class SendMarksTheAccess(unittest.TestCase):

    def setUp(self):
        self.cache = _Cache()
        self.logins = {
            "A1": {"blz": "99999999", "fints_login": "user1"},
            "A2": {"blz": "99999999", "fints_login": "user1"},
            "B1": {"blz": "99999999", "fints_login": "user2"},
            "C1": {"blz": "88888888", "fints_login": "user1"},
        }
        frappe = _fake_frappe(self.cache, self.logins)
        self.mod = load_against(self, "kefiya.utils.access_guard", {
            "frappe": frappe, "frappe.utils": frappe.utils})

    def test_a_send_marks_every_account_of_its_access(self):
        self.mod.note_send_activity("A1")
        self.assertTrue(self.mod.send_activity_on_access("A1"))
        self.assertTrue(self.mod.send_activity_on_access("A2"))

    def test_other_accesses_stay_free(self):
        self.mod.note_send_activity("A1")
        self.assertFalse(self.mod.send_activity_on_access("B1"))
        self.assertFalse(self.mod.send_activity_on_access("C1"))

    def test_the_mark_expires(self):
        self.mod.note_send_activity("A1")
        key = next(iter(self.cache.data))
        self.assertEqual(self.cache.ttl[key], self.mod.SEND_ACTIVITY_SECONDS)

    def test_the_key_carries_no_login_name(self):
        self.mod.note_send_activity("A1")
        key = next(iter(self.cache.data))
        self.assertNotIn("user1", key)
        self.assertNotIn("99999999", key)

    def test_siblings(self):
        self.assertEqual(sorted(self.mod.logins_of_access("A1")),
                         ["A1", "A2"])

    def test_the_end_of_a_send_takes_the_mark_away(self):
        """22.12.2026: a send long gone through kept the access from being
        fetched for five minutes."""
        self.mod.note_send_activity("A1")
        self.mod.clear_send_activity("A2")
        self.assertFalse(self.mod.send_activity_on_access("A1"))

    def _park(self, login, minutes_ago, decoupled=1):
        self.logins[login].update({
            "stored_tan_state": "parked",
            "stored_tan_state_decoupled": decoupled,
            "tan_state_updated": NOW - datetime.timedelta(
                minutes=minutes_ago)})

    def test_a_parked_release_holds_the_access(self):
        """Between two asks the mark is gone; the parked release is what
        keeps a fetch from taking the dialog away."""
        self._park("A2", 3)
        self.assertTrue(self.mod.send_activity_on_access("A1"))
        self.assertFalse(self.mod.send_activity_on_access("B1"))

    def test_an_old_parked_release_does_not(self):
        self._park("A2", self.mod.RELEASE_OPEN_MINUTES + 1)
        self.assertFalse(self.mod.send_activity_on_access("A1"))
        self.assertIsNone(self.mod.parked_release_on_access("A1"))

    def test_the_fetch_names_the_release_to_collect(self):
        self._park("A2", 3)
        summary = self.mod.skipped_for_send("A1")
        self.assertTrue(summary["skipped"])
        self.assertEqual(summary["release_waiting"]["login"], "A2")
        self.assertTrue(summary["release_waiting"]["decoupled"])

    def test_a_waiting_tan_is_named_but_not_collected(self):
        """A photoTAN wants digits; the page cannot collect it with an
        empty TAN."""
        self._park("A2", 3, decoupled=0)
        summary = self.mod.skipped_for_send("A1")
        self.assertNotIn("release_waiting", summary)
        self.assertIn("TAN", summary["message"])

    def test_a_live_send_says_so(self):
        self.mod.note_send_activity("A1")
        summary = self.mod.skipped_for_send("A2")
        self.assertNotIn("release_waiting", summary)
        self.assertIn("being sent", summary["message"])

    def test_unknown_login_is_harmless(self):
        self.mod.note_send_activity("nope")
        self.assertFalse(self.mod.send_activity_on_access("nope"))
        self.assertEqual(self.cache.data, {})


def _block(src, name):
    start = src.index("def " + name + "(")
    end = src.find("\ndef ", start + 1)
    return src[start:end]


class TheSendPathsAsk(unittest.TestCase):
    """Before the send lock, i.e. before anything goes to the bank."""

    def setUp(self):
        self.client = (ROOT / "utils" / "client.py").read_text()

    def _guarded_before(self, name, anchor):
        body = _block(self.client, name)
        self.assertIn("access_guard.fetch_running_on_access(", body)
        self.assertIn("access_guard.note_send_activity(", body)
        self.assertLess(body.index("access_guard.fetch_running_on_access("),
                        body.index(anchor), name)
        # Marked only once nothing can turn the send away any more, and the
        # mark goes when the request ends (22.12.2026).
        self.assertLess(body.index(anchor),
                        body.index("access_guard.note_send_activity("), name)
        self.assertIn("    finally:\n"
                      "        access_guard.clear_send_activity(", body)
        self.assertLess(body.index("access_guard.note_send_activity("),
                        body.index("access_guard.clear_send_activity("), name)

    def test_single_transfer(self):
        self._guarded_before("submit_kefiya_transfer", "_claim_send_lock(")

    def test_outbox(self):
        self._guarded_before("send_transfer_outbox", "_claim_send_lock(")

    def test_payment_request(self):
        self._guarded_before("submit_payment_request_via_fints",
                             "_claim_send_lock(")

    def test_release_keeps_the_mark_but_is_never_refused(self):
        """The order is at the bank already; its release must be collected
        whatever else runs."""
        body = _block(self.client, "send_transfer_tan")
        self.assertIn("access_guard.note_send_activity(kefiya_login)", body)
        self.assertIn("access_guard.clear_send_activity(kefiya_login)", body)
        self.assertNotIn("fetch_running_on_access", body)

    def test_the_outbox_is_marked_after_its_checks(self):
        body = _block(self.client, "send_transfer_outbox")
        for check in ("funds_check.check(", "_refuse_over_limit(",
                      "_refuse_unsupported("):
            self.assertLess(body.index(check),
                            body.index("access_guard.note_send_activity("))


class TheFetchPathsAsk(unittest.TestCase):

    def test_fetch_all(self):
        body = _block((ROOT / "utils" / "client.py").read_text(), "fetch_all")
        self.assertIn("access_guard.send_activity_on_access(kefiya_login)",
                      body)
        self.assertIn("access_guard.skipped_for_send(kefiya_login)", body)
        self.assertLess(body.index("send_activity_on_access"),
                        body.index("import_fints_transactions("))

    def test_schedule(self):
        src = (ROOT / "kefiya" / "doctype" / "kefiya_schedule"
               / "kefiya_schedule.py").read_text()
        body = _block(src, "scheduled_import_fints_payments")
        self.assertIn("access_guard.send_activity_on_access(login_name)",
                      body)
        self.assertLess(body.index("send_activity_on_access"),
                        body.index("import_fints_transactions"))

    def test_fetch_after_sending(self):
        src = (ROOT / "utils" / "followup_fetch.py").read_text()
        self.assertIn("access_guard.send_activity_on_access(login)",
                      _block(src, "_access_busy"))
        self.assertIn("access_guard.send_activity_on_access(login)",
                      _block(src, "fetch"))


class TheFetchPageCollectsTheRelease(unittest.TestCase):
    """22.12.2026: "Nicht abgerufen" and nothing on screen to release."""

    def test_the_release_box_opens(self):
        src = (ROOT / "public" / "js" / "controllers"
               / "bank_refresh.js").read_text()
        self.assertIn("if (x.release_waiting) collectRelease(", src)
        body = src.split("function collectRelease(")[1].split(
            "\n    function ")[0]
        self.assertIn("kefiya.await_release({", body)
        # Nothing is named that the server did not tie to this release:
        # the statement marks the orders.
        self.assertIn("names: []", body)
        self.assertIn("maybeResume()", body)


class OneAnswerToAParkedChallengeAtATime(unittest.TestCase):
    """22.12.2026, Volksbank: two requests resumed one parked dialog, the
    bank refused the second with "9120 ... nicht die erwartete
    Nachrichtennummer", and the release failed twice in the same second."""

    def test_the_server_answers_one_at_a_time(self):
        body = _block((ROOT / "utils" / "client.py").read_text(),
                      "send_transfer_tan")
        claim = body.index("_claim_send_lock(answer_key")
        self.assertLess(claim, body.index("FinTSController(kefiya_login,"))
        # The second one does not ask the bank: "not yet", ask again.
        self.assertIn('return {"status": "tan_required", "docname":'
                      ' kefiya_login,\n                "busy": True}', body)
        self.assertIn("    finally:\n"
                      "        frappe.cache().delete_value(answer_key)", body)

    def test_the_page_asks_in_one_loop_per_access(self):
        src = (ROOT / "public" / "js" / "controllers"
               / "tan_prompt.js").read_text()
        body = src.split("function awaitRelease(")[1].split(
            "\n    kefiya.await_release")[0]
        self.assertLess(body.index("if (joiners[login]) {"),
                        body.index("function ask()"))
        self.assertIn("joiners[login].push(opts.done);", body)
        self.assertIn("done(status, message, { joined: true });", body)

    def test_a_joined_wait_does_not_say_it_again(self):
        for name in ("payment_outbox.js", "fints_transfer_flow.js"):
            src = (ROOT / "public" / "js" / "controllers" / name).read_text()
            self.assertIn("if (how && how.joined)", src, name)
