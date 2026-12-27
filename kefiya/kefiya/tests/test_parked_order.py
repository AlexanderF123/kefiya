# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""An order's parked release is answered by whoever came to answer it.

Measured on 22.12.2026 at a Volksbank account: a fetch started 18 minutes
after an instant transfer had asked for its release, resumed that release in
a dialog the bank had dropped ("9800 Fehlender Dialogkontext"), and the order
was sent a second time nine minutes later -- with nobody knowing whether the
first one had been executed.

The rules run here, and so do the functions of client.py and
fints_controller.py that apply them, cut out of their files and given a small
stand-in for frappe. A bank is not part of it.
"""

import ast
import datetime
import os
import textwrap
import types
import unittest

from kefiya.kefiya.tests.module_isolation import load_against
from kefiya.utils import parked_order

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(os.path.dirname(HERE))
NOW = datetime.datetime(2026, 12, 22, 14, 23)

try:
    import fints.client  # noqa: F401
except ImportError:
    fints = None
else:
    import fints


def _read(*parts):
    with open(os.path.join(APP, *parts), encoding="utf-8") as handle:
        return handle.read()


def _cut(source, name, namespace):
    """The function or method `name` of this source, runnable on its own."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            code = textwrap.dedent("\n".join(
                source.split("\n")[node.lineno - 1:node.end_lineno]))
            exec(code, namespace)
            return namespace[name]
    raise AssertionError(name)


class TheRule(unittest.TestCase):

    def test_who_came_to_answer_it_answers_it(self):
        for still_open in (True, False):
            self.assertEqual(parked_order.what_to_do(True, True, still_open),
                             parked_order.ANSWER)

    def test_a_login_challenge_is_resumed_by_everybody(self):
        self.assertEqual(parked_order.what_to_do(False, False, False),
                         parked_order.ANSWER)

    def test_an_order_is_left_alone_and_later_forgotten(self):
        self.assertEqual(parked_order.what_to_do(True, False, True),
                         parked_order.LEAVE)
        self.assertEqual(parked_order.what_to_do(True, False, False),
                         parked_order.FORGET)


class ACertainNo(unittest.TestCase):

    def test_cancelled_and_not_numeric(self):
        self.assertTrue(parked_order.refused_for_certain(
            [("9050", "", None), ("9210", "", None)]))
        self.assertTrue(parked_order.refused_for_certain(
            [("9941", "", None)]))

    def test_everything_else_is_not_known(self):
        for codes in (("9800", "9010"), ("9120",), ("9390",), ("9010",),
                      ("9210", "9800"), ("9210", "0900"), ()):
            self.assertFalse(parked_order.refused_for_certain(
                [(code, "", None) for code in codes]), codes)
        self.assertFalse(parked_order.refused_for_certain(None))


@unittest.skipIf(fints is None, "python-fints is not installed")
class WhatIsParked(unittest.TestCase):
    """Read off a challenge as python-fints really stores it."""

    def _blob(self, command_seg):
        from fints.client import NeedTANResponse
        from fints.segments.auth import HITAN6

        return NeedTANResponse(
            command_seg, HITAN6(tan_process="4", task_reference="x",
                                challenge="Bitte freigeben"),
            "_continue_sepa_transfer", False, True).get_data()

    def test_a_transfer_is_an_order(self):
        from fints.formals import KTI1
        from fints.segments.transfer import HKIPZ1

        self.assertTrue(parked_order.is_order(self._blob(HKIPZ1(
            account=KTI1(iban="DE89999999990001111111", bic="XXXXDEXXXXX"),
            sepa_descriptor="urn", sepa_pain_message=b"<x/>"))))

    def test_the_dialog_opening_is_not(self):
        self.assertFalse(parked_order.is_order(self._blob(None)))

    def test_a_read_is_not(self):
        from fints.segments.accounts import HKSPA1

        self.assertFalse(parked_order.is_order(self._blob(HKSPA1())))

    def test_unreadable_counts_as_an_order(self):
        self.assertTrue(parked_order.is_order(b"not a challenge"))


class _Waiting(Exception):
    pass


class TheControllerAsksTheRule(unittest.TestCase):

    def setUp(self):
        self.source = _read("utils", "fints_controller.py")

    def _run(self, minutes, answering=False, decoupled=1, order=True):
        rule = types.SimpleNamespace(
            is_order=lambda blob: order, what_to_do=parked_order.what_to_do,
            LEAVE=parked_order.LEAVE, FORGET=parked_order.FORGET)
        method = _cut(self.source, "__leave_the_order_alone", {
            "cint": int, "now_datetime": lambda: NOW,
            "time_diff_in_hours":
                lambda a, b: (a - b).total_seconds() / 3600,
            "access_guard": types.SimpleNamespace(RELEASE_OPEN_MINUTES=15),
            "parked_order": rule, "TanInteractionRequired": _Waiting,
            "_": lambda text: text})
        login = types.SimpleNamespace(
            name="L", stored_tan_blob=b"x",
            stored_tan_state_decoupled=decoupled,
            tan_state_updated=NOW - datetime.timedelta(minutes=minutes))
        return method(types.SimpleNamespace(kefiya_login=login), answering)

    def test_a_fetch_after_18_minutes_forgets_it(self):
        self.assertTrue(self._run(18))

    def test_a_fetch_after_5_minutes_waits(self):
        with self.assertRaises(_Waiting):
            self._run(5)

    def test_the_release_itself_is_answered_at_any_age(self):
        self.assertFalse(self._run(5, answering=True))
        self.assertFalse(self._run(18, answering=True))

    def test_a_login_release_and_a_typed_tan_keep_their_rules(self):
        self.assertFalse(self._run(18, order=False))
        self.assertFalse(self._run(18, decoupled=0))

    def test_asked_before_the_bank_is(self):
        self.assertLess(
            self.source.index("elif self.__leave_the_order_alone(answering)"),
            self.source.index("self._resume_and_answer_the_parked_tan(tan)"))

    def test_only_the_two_answering_endpoints_say_so(self):
        client = _read("utils", "client.py")
        for name, count in (("send_transfer_tan", 1),
                            ("resolve_tan_interaction", 2)):
            body = client.split("def " + name + "(")[1].split("\ndef ")[0]
            self.assertEqual(body.count("answering=True"), count, name)
        self.assertEqual(client.count("answering=True"), 3)


class ANewSendWaits(unittest.TestCase):

    def _guard(self, parked, order=True):
        frappe = types.ModuleType("frappe")
        frappe._ = lambda text: text
        frappe.get_doc = lambda *a: types.SimpleNamespace(stored_tan_blob=b"")
        mod = load_against(self, "kefiya.utils.access_guard",
                           {"frappe": frappe})
        mod.parked_release_on_access = lambda login: parked
        original = parked_order.is_order
        self.addCleanup(setattr, parked_order, "is_order", original)
        parked_order.is_order = lambda blob: order
        return mod

    def test_for_another_orders_release(self):
        answer = self._guard({"login": "L2", "decoupled": True}) \
            .order_waiting_answer("L1")
        self.assertEqual(answer["status"], "error")
        self.assertIn("L2", answer["message"])

    def test_not_for_a_login_release_a_typed_tan_or_nothing(self):
        waiting = {"login": "L2", "decoupled": True}
        self.assertIsNone(self._guard(waiting, order=False)
                          .order_waiting_answer("L1"))
        self.assertIsNone(self._guard(dict(waiting, decoupled=False))
                          .order_waiting_answer("L1"))
        self.assertIsNone(self._guard(None).order_waiting_answer("L1"))

    def test_every_send_asks_before_it_claims(self):
        client = _read("utils", "client.py")
        for name, ask, claim in (
                ("submit_kefiya_transfer", "_release_in_the_way(",
                 "_claim_send_lock("),
                ("send_transfer_outbox", "_release_in_the_way(",
                 "_claim_send_lock("),
                ("submit_payment_request_via_fints", "order_waiting_answer(",
                 "_claim_send_lock("),
                ("approve_vop_transfer", "order_waiting_answer(",
                 "FinTSController(")):
            body = client.split("def " + name + "(")[1].split("\ndef ")[0]
            self.assertLess(body.index(ask), body.index(claim), name)


class _Order(dict):
    def __init__(self, name, since=None):
        super().__init__(release_unclear_since=since)
        self.name, self.release_unclear_since = name, since
        self.comments = []

    def add_comment(self, kind, text):
        self.comments.append(text)


class ASecondSendIsAskedFor(unittest.TestCase):

    def _ask(self, docs, checked):
        frappe = types.ModuleType("frappe")
        frappe.session = types.SimpleNamespace(user="u@example.com")
        utils = types.ModuleType("frappe.utils")
        utils.cint = lambda value: int(value or 0)
        utils.format_datetime = str
        frappe.utils = utils
        from kefiya.kefiya.tests.module_isolation import stand_ins

        stand_ins(self, {"frappe": frappe, "frappe.utils": utils})
        return _cut(_read("utils", "client.py"), "_ask_after_unclear_release",
                    {"frappe": frappe, "_": lambda text: text})(docs, checked)

    def test_an_order_in_doubt_stops_the_send(self):
        answer = self._ask([_Order("A"), _Order("B", NOW)], 0)
        self.assertTrue(answer["outcome_unknown"])
        self.assertEqual(answer["names"], ["B"])

    def test_nothing_in_doubt_goes_on(self):
        self.assertIsNone(self._ask([_Order("A")], 0))

    def test_who_looked_may_send_and_it_is_written_down(self):
        order = _Order("B", NOW)
        self.assertIsNone(self._ask([order], 1))
        self.assertIn("u@example.com", order.comments[0])

    def test_sent_or_booked_ends_the_doubt(self):
        for path, name in (("client.py", "_mark_sent"),
                           ("transfers_seen_at_bank.py", "_mark")):
            body = _read("utils", path).split(
                "def " + name + "(")[1].split("\ndef ")[0]
            self.assertIn('db_set("release_unclear_since", None)', body)

    def test_the_pages_ask(self):
        for name in ("payment_outbox.js", "fints_transfer_flow.js"):
            source = _read("public", "js", "controllers", name)
            self.assertIn("m.outcome_unknown" if "outbox" in name
                          else "msg.outcome_unknown", source)
            self.assertIn("checked_at_bank: checked ? 1 : 0", source)


if __name__ == "__main__":
    unittest.main()
