# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Scalable Capital: what is booked, what is held back, and the tokens.

The records follow the output schema the service publishes; all values are
invented. The second half RUNS kefiya.utils.scalable against a small stand-in
for frappe and for the service -- a test that only reads the source would not
notice a missing import before the first real sign-in.
"""

import contextlib
import datetime
import importlib
import json
import sys
import time
import types
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from kefiya.utils import scalable_rows as sr

WHEN = "2026-11-17T09:12:00.000Z"


def trade(tx="t1", side="BUY", amount="-100.99", status="SETTLED", **more):
    return dict({"id": tx, "kind": "security", "status": status,
                 "currency": "EUR", "isCancellation": False,
                 "lastEventAt": WHEN, "description": "Example ETF",
                 "security": {"side": side, "amount": amount, "quantity": "3",
                              "isin": "IE0000000001"}}, **more)


def cash(tx="c1", kind="DEPOSIT", amount="250", status="SETTLED", **more):
    return dict({"id": tx, "kind": "cash", "status": status,
                 "currency": "EUR", "lastEventAt": WHEN, "description": "",
                 "cash": {"transactionType": kind, "amount": amount}}, **more)


def overnight(tx="o1", kind="INTEREST", amount="0.42", **more):
    return dict({"id": tx, "status": "SETTLED", "currency": "EUR",
                 "lastEventAt": WHEN, "cashTransactionType": kind,
                 "amount": amount}, **more)


class TestWhatIsBooked(unittest.TestCase):

    def test_a_trade_with_its_sign(self):
        what, entry = sr.decide(trade(), sr.BROKER)
        self.assertEqual(what, sr.BOOK)
        self.assertEqual(entry["amount"], -100.99)
        self.assertEqual(entry["date"], "2026-11-17")
        self.assertEqual(entry["reference"], "SCALABLE-t1")
        self.assertIn("ISIN IE0000000001", entry["description"])
        self.assertEqual(
            sr.decide(trade(side="SELL", amount="50"), sr.BROKER)[1]["amount"],
            50.0)

    def test_a_sign_against_the_side_is_held_back(self):
        for record, kind in (
                (trade(amount="100"), sr.BROKER),
                (trade(side="SELL", amount="-5"), sr.BROKER),
                (cash(kind="WITHDRAWAL", amount="75"), sr.BROKER),
                (cash(kind="DEPOSIT", amount="-75"), sr.BROKER),
                (overnight(kind="WITHDRAWAL", amount="100"), sr.OVERNIGHT)):
            self.assertEqual(sr.decide(record, kind), (sr.HELD, "sign"))

    def test_other_cash_keeps_its_sign(self):
        for amount in ("-1.25", "1.25"):
            self.assertEqual(sr.decide(cash(kind="TAX", amount=amount),
                                       sr.BROKER)[1]["amount"], float(amount))

    def test_not_settled_is_open_and_dead_is_ignored(self):
        for status in ("FILLED", "PENDING", "PARTIAL_FILLED", "CREATED"):
            self.assertEqual(sr.decide(trade(status=status), sr.BROKER)[0],
                             sr.OPEN)
        for status in ("CANCELLED", "REJECTED", "EXPIRED"):
            self.assertEqual(sr.decide(trade(status=status), sr.BROKER)[0],
                             sr.IGNORED)

    def test_what_is_not_understood_is_held_back(self):
        for record in (trade(isCancellation=True), trade(currency=None),
                       trade(lastEventAt=None), trade(status=None),
                       trade(amount=None), trade(amount="NaN"),
                       trade(side="SWAP"), trade(tx=None),
                       trade(kind="eltif"), trade(kind="unknown"),
                       cash(kind=None)):
            self.assertEqual(sr.decide(record, sr.BROKER)[0], sr.HELD, record)

    def test_shares_carried_over_move_no_money(self):
        record = trade(kind="non_trade_security", security=None)
        self.assertEqual(sr.decide(record, sr.BROKER)[0], sr.IGNORED)
        self.assertEqual(sr.decide(trade(amount="0"), sr.BROKER)[0],
                         sr.IGNORED)

    def test_the_day_is_the_german_one(self):
        self.assertEqual(str(sr.day_of("2026-12-31T23:30:00Z")), "2027-01-01")
        self.assertEqual(sr.as_iso(datetime.date(2026, 7, 1)),
                         "2026-06-30T22:00:00Z")

    def test_each_id_once_and_the_next_run_starts_at_the_oldest_open(self):
        out = sr.sort_out([
            trade("a"), trade("a"), trade("b"),
            trade("c", status="FILLED", lastEventAt="2026-11-10T10:00:00Z"),
            trade("d", kind="eltif", lastEventAt="2026-11-05T10:00:00Z")],
            sr.BROKER)
        self.assertEqual([e["reference"] for e in out["entries"]],
                         ["SCALABLE-a", "SCALABLE-b"])
        self.assertEqual((out["open"], out["held"]), (1, {"kind eltif": 1}))
        self.assertEqual(str(out["resume"]), "2026-11-05")


class TestAnswers(unittest.TestCase):

    def test_json_and_event_stream(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"a": "ä"}})
        for text in (body, "event: message\ndata: " + body + "\n\n"):
            self.assertEqual(sr.result_of(sr.message_of(text)), {"a": "ä"})
        for text in ("", "<html>", "data: nothing", "[]"):
            with self.assertRaises(sr.AnswerError):
                sr.message_of(text)

    def test_errors_carry_the_services_code(self):
        for result in ({"structuredContent": {"error": {
                "code": "rate_limited", "message": "x"}}},
                {"isError": True, "content": [{"type": "text", "text":
                 '{"error": {"code": "rate_limited"}}'}]}):
            with self.assertRaises(sr.AnswerError) as caught:
                sr.payload_of(result)
            self.assertEqual(caught.exception.code, "rate_limited")
        with self.assertRaises(sr.AnswerError):
            sr.payload_of({"isError": True, "content": []})

    def test_the_address_is_checked_against_the_login(self):
        good = sr.REDIRECT_URI + "?code=abc&state=s1"
        self.assertEqual(sr.code_from("  " + good + "\n", "s1"), "abc")
        for address, code in ((good, "wrong_state"), ("", "no_code"),
                              (sr.REDIRECT_URI + "?code=abc", "no_code")):
            with self.assertRaises(sr.AnswerError) as caught:
                sr.code_from(address, "other")
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(sr.AnswerError) as caught:
            sr.code_from(sr.REDIRECT_URI + "?error=access_denied&state=s1",
                         "s1")
        self.assertEqual(caught.exception.code, "refused")

    def test_pkce_as_in_the_standard(self):
        # RFC 7636, appendix B.
        self.assertEqual(
            sr.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")

    def test_no_tool_that_writes_can_be_called(self):
        for tool in sr.READ_TOOLS:
            self.assertRegex(tool, r"^(get|list)_")
        self.assertFalse(sr.READ_TOOLS & sr.TRADING_TOOLS)


class Row(dict):
    __getattr__ = dict.get


class FakeDB:
    def __init__(self, site):
        self.site = site

    def commit(self):
        self.site.log.append("commit")

    def rollback(self, save_point=None):
        pass

    def savepoint(self, name):
        pass

    def get_value(self, doctype, name, field, as_dict=False):
        return self.site.values.get((doctype, name), {}).get(field)

    def set_value(self, doctype, name, field, value=None, **_kw):
        values = field if isinstance(field, dict) else {field: value}
        self.site.values.setdefault((doctype, name), {}).update(values)

    def exists(self, doctype, filters):
        return any(b["reference_number"] == filters["reference_number"]
                   for b in self.site.bookings)

    def sql(self, _query, _values):
        return [[sum(b["deposit"] - b["withdrawal"]
                     for b in self.site.bookings)]]


class Site:
    """The parts of frappe, of kefiya and of Scalable that are touched."""

    def __init__(self):
        self.log, self.secrets, self.cache = [], {}, {}
        self.values = {("Kefiya Scalable Connection", "C"): {
            "client_id": "client", "token_expires_at": 0},
            ("Bank Account", "BA"): {"company": "Example"}}
        self.bookings, self.sent, self.pages = [], [], {}
        self.balance = 149.01
        self.token_status, self.token_number = 200, 0
        self.valid = None
        self.account = Row(name="row", account_title="Broker",
                           account_type=sr.BROKER, external_id="p1",
                           bank_account="BA", enabled=1,
                           fetch_from="2026-01-01", fetched_until=None)

    # -- Scalable
    def post(self, url, **kwargs):
        self.sent.append((url, kwargs))
        path = urlsplit(url).path
        if path == "/register":
            return self.answer(201, {"client_id": "new"})
        if path == "/token":
            if self.token_status != 200:
                return self.answer(self.token_status,
                                   {"error": "invalid_grant"})
            self.token_number += 1
            self.valid = "access{0}".format(self.token_number)
            return self.answer(200, {
                "access_token": self.valid, "expires_in": 1200,
                "refresh_token": "refresh{0}".format(self.token_number)})
        if kwargs["headers"]["Authorization"] != "Bearer " + str(self.valid):
            return self.answer(401, {"error": "invalid_token"})
        body = kwargs["json"]
        if body["method"] == "tools/list":
            return self.rpc({"tools": [{"name": "submit_buy_order"}]})
        name = body["params"]["name"]
        if name == "get_portfolio_cash_breakdown":
            data = {"cash": {"cashBalance": self.balance}}
        else:
            data = self.pages[body["params"]["arguments"].get("cursor")]
        return self.rpc({"content": [{"type": "text",
                                      "text": json.dumps(data)}]})

    def rpc(self, result):
        return self.answer(200, {"jsonrpc": "2.0", "id": 1, "result": result})

    @staticmethod
    def answer(status, data):
        return types.SimpleNamespace(status_code=status, encoding=None,
                                     text=json.dumps(data), json=lambda: data)

    # -- kefiya and frappe
    def create_booking(self, bank_account, entry, reference, company):
        amount = entry["amount"]
        self.bookings.append(Row(
            date=entry["date"], reference_number=reference,
            deposit=max(amount, 0), withdrawal=max(-amount, 0)))

    def get_doc(self, doctype, name=None):
        if doctype == "Kefiya Scalable Connection":
            return Row(accounts=[self.account])
        doc = Row(meta=types.SimpleNamespace(
            has_field=lambda f: f == "custom_account_balance"))
        doc["db_set"] = lambda values, **_kw: self.values[
            (doctype, name)].update(values)
        return doc

    def modules(self):
        class ValidationError(Exception):
            pass

        class LockTimeoutError(Exception):
            pass

        def throw(message, exc=ValidationError):
            raise exc(message)

        def get_datetime(value):
            if isinstance(value, datetime.datetime):
                return value
            return datetime.datetime.fromisoformat(str(value))

        frappe = types.ModuleType("frappe")
        frappe._ = lambda text: text
        frappe.ValidationError = ValidationError
        frappe.throw = throw
        frappe.whitelist = lambda **_kw: lambda method: method
        frappe.scrub = lambda text: text.lower()
        frappe.db = FakeDB(self)
        frappe.session = types.SimpleNamespace(user="u@example.com")
        frappe.has_permission = lambda *_a, **_kw: True
        frappe.get_doc = self.get_doc
        frappe.get_all = lambda *_a, **_kw: list(self.bookings)
        frappe.get_traceback = lambda: ""
        frappe.log_error = lambda **kw: self.log.append(kw)
        frappe.cache = lambda: types.SimpleNamespace(
            set_value=lambda k, v, expires_in_sec=None:
                self.cache.__setitem__(k, v),
            get_value=self.cache.get,
            delete_value=lambda k: self.cache.pop(k, None))

        utils = types.ModuleType("frappe.utils")
        utils.cint = lambda v: int(v or 0)
        utils.flt = lambda v, p=None: round(float(v or 0), p or 9)
        utils.get_datetime = get_datetime
        utils.getdate = lambda v=None: (
            get_datetime(v).date() if v else datetime.date(2026, 12, 1))
        utils.now_datetime = lambda: datetime.datetime(2026, 12, 1, 8)
        frappe.utils = utils

        password = types.ModuleType("frappe.utils.password")

        def store(_doctype, _name, value, field):
            self.secrets[field] = value
            self.log.append("stored " + field)

        password.get_decrypted_password = (
            lambda _d, _n, field, raise_exception: self.secrets.get(field))
        password.set_encrypted_password = store
        password.remove_encrypted_password = (
            lambda _d, _n, field: self.secrets.pop(field, None))

        lock = types.ModuleType("frappe.utils.synchronization")
        lock.filelock = lambda *_a, **_kw: contextlib.nullcontext()
        file_lock = types.ModuleType("frappe.utils.file_lock")
        file_lock.LockTimeoutError = LockTimeoutError

        imports = types.ModuleType("kefiya.utils.statement_import")
        imports.create_booking = self.create_booking
        imports.account_currency_of = lambda _account: "EUR"
        imports.currency_fits = lambda entry, account: entry == account

        requests = types.ModuleType("requests")
        requests.post = self.post
        return {"frappe": frappe, "frappe.utils": utils,
                "frappe.utils.password": password,
                "frappe.utils.synchronization": lock,
                "frappe.utils.file_lock": file_lock,
                "kefiya.utils.statement_import": imports,
                "requests": requests}


class TestTheRun(unittest.TestCase):

    def setUp(self):
        import kefiya.utils as package

        self.site = Site()
        self.site.secrets["refresh_token"] = "refresh0"
        patcher = mock.patch.dict(sys.modules, self.site.modules())
        patcher.start()
        self.addCleanup(patcher.stop)
        # Both ways a module is found: sys.modules and the package attribute.
        sys.modules.pop("kefiya.utils.scalable", None)
        fake = mock.patch.object(
            package, "statement_import",
            sys.modules["kefiya.utils.statement_import"], create=True)
        fake.start()
        self.addCleanup(fake.stop)
        self.scalable = importlib.import_module("kefiya.utils.scalable")
        self.addCleanup(lambda: package.__dict__.pop("scalable", None))

        self.site.pages = {
            None: {"transactions": [cash("c1", amount="250"), trade("t1")],
                   "page": {"nextCursor": "n"}},
            "n": {"transactions": [trade("t1"),
                                   trade("t2", status="FILLED")],
                  "page": {"nextCursor": None}}}

    def fetch(self, dry=False):
        result = self.scalable.fetch_connection("C", dry=dry)
        return result["accounts"][0], result["summary"]

    def test_a_dry_run_writes_nothing(self):
        result, _summary = self.fetch(dry=True)
        self.assertEqual((result["new"], result["open"]), (2, 1))
        self.assertEqual(result["difference"], 0)
        self.assertEqual(self.site.bookings, [])
        self.assertNotIn(("Kefiya Scalable Account", "row"), self.site.values)
        self.assertNotIn("custom_account_balance",
                         self.site.values[("Bank Account", "BA")])

    def test_a_run_books_once_and_keeps_the_open_one_in_the_window(self):
        result, _summary = self.fetch()
        self.assertEqual((result["new"], result["failed"]), (2, 0))
        self.assertEqual(result["difference"], 0)
        self.assertEqual(self.site.values[("Bank Account", "BA")]
                         ["custom_account_balance"], 149.01)
        self.assertEqual(
            str(self.site.values[("Kefiya Scalable Account", "row")]
                ["fetched_until"])[:10], "2026-11-17")
        again, _summary = self.fetch()
        self.assertEqual((again["new"], again["already_there"]), (0, 2))
        self.assertEqual(len(self.site.bookings), 2)

    def test_two_equal_amounts_are_two_bookings_even_a_run_apart(self):
        self.site.pages = {None: {"transactions": [trade("t1")], "page": {}}}
        self.fetch()
        self.site.pages = {None: {"transactions": [trade("t1"), trade("t2")],
                                  "page": {}}}
        self.assertEqual(self.fetch()[0]["new"], 1)
        self.assertEqual(len(self.site.bookings), 2)

    def test_a_booking_from_a_file_is_recognised(self):
        self.site.bookings.append(Row(date="2026-11-17", deposit=250,
                                      withdrawal=0, reference_number="X"))
        self.assertEqual(self.fetch()[0]["new"], 1)

    def test_a_list_that_repeats_itself_books_nothing(self):
        self.site.pages["n"]["page"]["nextCursor"] = "n"
        result, summary = self.fetch()
        self.assertIn("does not end", result["error"])
        self.assertIn("does not end", summary)
        self.assertEqual(self.site.bookings, [])

    def test_the_new_refresh_token_is_committed_before_it_is_used(self):
        self.fetch()
        log = self.site.log
        self.assertEqual(self.site.secrets["refresh_token"], "refresh1")
        self.assertEqual(log[log.index("stored refresh_token") + 1], "commit")
        paths = [urlsplit(url).path for url, _kw in self.site.sent]
        self.assertEqual(paths.count("/token"), 1)

    def test_a_token_ended_early_is_renewed_once(self):
        self.site.secrets["access_token"] = "stale"
        self.site.values[("Kefiya Scalable Connection", "C")][
            "token_expires_at"] = time.time() + 1000
        self.assertEqual(self.fetch()[0]["new"], 2)

    def test_a_refused_refresh_asks_for_a_sign_in(self):
        self.site.token_status = 400
        with self.assertRaises(self.scalable.SignInRequired):
            self.fetch()
        self.assertEqual(self.site.secrets, {})
        self.assertEqual(self.site.values[("Kefiya Scalable Connection", "C")]
                         ["connection_state"], "Sign-in Required")

    def test_an_outage_keeps_the_login(self):
        self.site.token_status = 503
        self.assertIn("503", self.fetch()[0]["error"])
        self.assertEqual(self.site.secrets["refresh_token"], "refresh0")

    def test_a_writing_call_never_leaves(self):
        with self.assertRaises(self.scalable.ScalableError):
            self.scalable.call("C", "submit_buy_order", {"isin": "X"})
        self.assertEqual(self.site.sent, [])

    def test_the_sign_in(self):
        self.site.values[("Kefiya Scalable Connection", "C")][
            "client_id"] = None
        url = self.scalable.start_sign_in("C")["url"]
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["client_id"], ["new"])
        address = "{0}?code=once&state={1}".format(sr.REDIRECT_URI,
                                                   query["state"][0])
        answer = self.scalable.finish_sign_in("C", address)
        self.assertTrue(answer["trading_allowed"])
        form = next(kw["data"] for url, kw in self.site.sent
                    if url.endswith("/token"))
        self.assertEqual(sr.challenge(form["code_verifier"]),
                         query["code_challenge"][0])
        # The code is spent, and so is the login it belonged to.
        with self.assertRaises(self.scalable.ScalableError):
            self.scalable.finish_sign_in("C", address)


class TestTheForm(unittest.TestCase):
    """Saving an old form must not undo what a fetch or a sign-in wrote."""

    def setUp(self):
        self.stored = Row(connection_state="Signed In", client_id="client")
        self.old_row = Row(name="r1", account_type=sr.BROKER,
                           external_id="p1", bank_account="BA",
                           fetch_from="2026-03-01",
                           fetched_until="2026-11-30")
        modules = Site().modules()
        frappe = modules["frappe"]
        frappe.db = types.SimpleNamespace(
            get_value=lambda *_a, **_kw: self.stored,
            exists=lambda *_a, **_kw: False)
        frappe.get_all = lambda *_a, **_kw: [self.old_row]

        class Document:
            doctype, name = "Kefiya Scalable Connection", "C"

            def is_new(self):
                return False

            def update(self, values):
                self.__dict__.update(values)

        document = types.ModuleType("frappe.model.document")
        document.Document = Document
        modules["frappe.model"] = types.ModuleType("frappe.model")
        modules["frappe.model.document"] = document
        path = ("kefiya.kefiya.doctype.kefiya_scalable_connection"
                ".kefiya_scalable_connection")
        with mock.patch.dict(sys.modules, modules):
            sys.modules.pop(path, None)
            self.module = importlib.import_module(path)
        self.error = frappe.ValidationError

    def save(self, *changes, **fields):
        doc = self.module.KefiyaScalableConnection()
        doc.update(dict({"connection_state": "Sign-in Required",
                         "client_id": None}, **fields))
        doc.accounts = []
        for index, change in enumerate(changes, 1):
            row = types.SimpleNamespace(**dict(
                self.old_row, idx=index, enabled=1, fetched_until=None,
                external_id="forged"))
            row.__dict__.update(change)
            doc.accounts.append(row)
        doc.validate()
        return doc

    def test_the_stored_state_wins(self):
        doc = self.save({})
        self.assertEqual((doc.connection_state, doc.client_id),
                         ("Signed In", "client"))
        self.assertEqual((doc.accounts[0].external_id,
                          doc.accounts[0].fetched_until),
                         ("p1", "2026-11-30"))

    def test_an_earlier_first_day_starts_from_the_beginning(self):
        for change in ({"fetch_from": "2025-01-01"}, {"bank_account": "B2"}):
            self.assertIsNone(self.save(change).accounts[0].fetched_until)
        later = self.save({"fetch_from": "2026-04-01"})
        self.assertEqual(later.accounts[0].fetched_until, "2026-11-30")

    def test_an_active_row_is_complete_and_no_account_is_used_twice(self):
        for changes in (({"bank_account": None},), ({"fetch_from": None},),
                        ({}, {"name": "r2"})):
            with self.assertRaises(self.error):
                self.save(*changes)


if __name__ == "__main__":
    unittest.main()
