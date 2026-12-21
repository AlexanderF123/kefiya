# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Accounts the bank lists only on HIUPD: found, described, addressed.

The pure parts run everywhere. What goes to the bank is checked against the
real python-fints segments, rendered as they would be sent; without the
library those tests are skipped, not passed.
"""

import importlib.util
import os
import sys
import unittest
from types import SimpleNamespace as NS

HAVE_FINTS = importlib.util.find_spec("fints") is not None

UTILS = os.path.join(os.path.dirname(__file__), "..", "..", "utils")
sys.path.insert(0, os.path.abspath(os.path.join(UTILS, "..", "..")))

from kefiya.utils import upd_accounts  # noqa: E402  (imports no frappe)

CONTROLLER = os.path.join(UTILS, "fints_controller.py")
QUIRKS = os.path.join(UTILS, "fints_bank_quirks.py")

#: Invented, with a valid checksum; bank code 37040044 as in the allowed list.
GIRO_IBAN = "DE89370400440532013000"
BANK = "37040044"
#: An invented loan at the same bank: number 0532013099, not in HKSPA.
LOAN_NUMBER = "532013099"
# The checksum does not matter to find(); it is never sent.
LOAN_IBAN = "DE" + "00" + BANK + LOAN_NUMBER.zfill(10)


def _hiupd(number, iban=None, account_type=1, allowed=("HKSAL", "HKKAZ"),
           subaccount=None, bank_code=BANK):
    return NS(
        account_information=NS(
            account_number=number, subaccount_number=subaccount,
            bank_identifier=NS(bank_code=bank_code)),
        iban=iban, account_type=account_type, account_currency="EUR",
        account_product_name="Product", name_account_owner_1="Invented",
        allowed_transactions=[NS(transaction=code) for code in allowed],
    )


class _Upd:
    def __init__(self, segments):
        self.segments = segments

    def find_segments(self, name):
        return list(self.segments)


def _connection(*segments):
    return NS(upd=_Upd(segments))


class TestListAndFind(unittest.TestCase):

    def setUp(self):
        self.listed = upd_accounts.listed_accounts(_connection(
            _hiupd("0532013000", iban=GIRO_IBAN, account_type=1,
                   allowed=("HKSAL", "HKKAZ", "HKCCS")),
            _hiupd(LOAN_NUMBER, account_type=40, allowed=("HKSAL",)),
            _hiupd("777", account_type=40, allowed=("HKPRO",)),
        ))

    def test_every_account_is_listed_with_its_kind(self):
        self.assertEqual(len(self.listed), 3)
        self.assertEqual(self.listed[0]["kind"], "Giro account")
        self.assertEqual(self.listed[1]["kind"], "Loan")
        self.assertIn("HKSAL", self.listed[1]["allowed"])

    def test_no_upd_is_an_empty_list(self):
        self.assertEqual(upd_accounts.listed_accounts(NS(upd=None)), [])
        self.assertEqual(upd_accounts.listed_accounts(None), [])

    def test_found_by_iban(self):
        self.assertIs(upd_accounts.find(self.listed, GIRO_IBAN),
                      self.listed[0])

    def test_found_by_the_number_inside_the_iban(self):
        found = upd_accounts.find(self.listed, LOAN_IBAN)
        self.assertIs(found, self.listed[1])

    def test_other_bank_code_is_not_found(self):
        other = "DE00" + "99999999" + LOAN_NUMBER.zfill(10)
        self.assertIsNone(upd_accounts.find(self.listed, other))

    def test_two_hits_by_number_are_no_hit(self):
        listed = upd_accounts.listed_accounts(_connection(
            _hiupd(LOAN_NUMBER, subaccount="1"),
            _hiupd(LOAN_NUMBER, subaccount="2"),
        ))
        self.assertIsNone(upd_accounts.find(listed, LOAN_IBAN))

    def test_the_bare_number_wins_over_its_subaccounts(self):
        listed = upd_accounts.listed_accounts(_connection(
            _hiupd(LOAN_NUMBER, subaccount="1"),
            _hiupd(LOAN_NUMBER),
        ))
        self.assertIs(upd_accounts.find(listed, LOAN_IBAN), listed[1])

    def test_readable(self):
        self.assertTrue(upd_accounts.readable(self.listed[1]))
        self.assertFalse(upd_accounts.readable(self.listed[2]))
        self.assertTrue(upd_accounts.readable({"allowed": set()}))

    def test_described_masked_and_marked(self):
        lines = upd_accounts.describe(self.listed, LOAN_IBAN)
        self.assertEqual(len(lines), 3)
        text = "\n".join(lines)
        self.assertNotIn(LOAN_NUMBER, text)
        self.assertNotIn(GIRO_IBAN, text)
        self.assertIn("***3099", lines[1])
        self.assertIn("Loan", lines[1])
        self.assertIn("looked for", lines[1])
        self.assertNotIn("looked for", lines[0])
        self.assertIn("no read allowed", lines[2])


@unittest.skipUnless(HAVE_FINTS, "python-fints is not installed")
class TestWhatGoesToTheBank(unittest.TestCase):

    def _account(self, iban=None):
        from fints.models import SEPAAccount
        return SEPAAccount(iban=iban, bic="COBADEFFXXX",
                           accountnumber=LOAN_NUMBER, subaccount=None,
                           blz=BANK)

    def _rendered(self, segment):
        from fints.types import SegmentSequence
        return SegmentSequence([segment]).render_bytes().decode("iso-8859-1")

    def test_hksal7_without_iban_goes_by_number_and_bank_code(self):
        from fints.segments.saldo import HKSAL7
        account = self._account()
        seg = HKSAL7(account=HKSAL7._fields["account"].type.from_sepa_account(
            account), all_accounts=False)
        self.assertTrue(upd_accounts.fill_national(seg, account))
        text = self._rendered(seg)
        self.assertIn(LOAN_NUMBER, text)
        self.assertIn(BANK, text)
        self.assertNotIn("COBADEFFXXX", text)

    def test_hkkaz7_without_iban_goes_by_number(self):
        from fints.segments.statement import HKKAZ7
        account = self._account()
        seg = HKKAZ7(account=HKKAZ7._fields["account"].type.from_sepa_account(
            account), all_accounts=False)
        upd_accounts.fill_national(seg, account)
        self.assertIn(LOAN_NUMBER, self._rendered(seg))

    def test_a_kti1_with_iban_is_left_alone(self):
        from fints.segments.saldo import HKSAL7
        account = self._account(iban=GIRO_IBAN)
        seg = HKSAL7(account=HKSAL7._fields["account"].type.from_sepa_account(
            account), all_accounts=False)
        self.assertFalse(upd_accounts.fill_national(seg, account))

    def test_the_older_national_account_needs_nothing(self):
        from fints.segments.saldo import HKSAL6
        account = self._account()
        seg = HKSAL6(account=HKSAL6._fields["account"].type.from_sepa_account(
            account), all_accounts=False)
        self.assertFalse(upd_accounts.fill_national(seg, account))
        self.assertIn(LOAN_NUMBER, self._rendered(seg))


class TestControllerWiring(unittest.TestCase):
    """Reads only: an order must never be addressed by account number."""

    @classmethod
    def setUpClass(cls):
        with open(CONTROLLER, encoding="utf-8") as handle:
            cls.source = handle.read()

    def _body(self, name):
        start = self.source.index("    def {0}(".format(name))
        end = self.source.find("\n    def ", start + 10)
        return self.source[start:end]

    def test_reads_ask_for_listed_accounts(self):
        for name in ("get_fints_transactions",
                     "get_fints_pending_transactions",
                     "get_fints_transactions_xml", "get_fints_balance"):
            self.assertIn("reading=True", self._body(name), name)

    def test_orders_do_not(self):
        for name in ("submit_sepa_transfer", "submit_sepa_debit",
                     "get_fints_standing_orders"):
            body = self._body(name)
            self.assertIn("_require_fints_account()", body, name)
            self.assertNotIn("reading=True", body, name)

    def test_the_list_is_logged_when_nothing_is_found(self):
        body = self._body("_require_fints_account")
        self.assertIn("self._log_listed_accounts(listed, iban)", body)
        self.assertLess(body.index("self._log_listed_accounts"),
                        body.index("frappe.throw(message)"))

    def test_the_hint_is_cleared_before_every_lookup(self):
        body = self._body("_require_fints_account")
        self.assertLess(body.index("self._address_by_number(None)"),
                        body.index("self.get_fints_account_by_iban(iban)"))

    def test_the_connection_fills_the_national_part(self):
        with open(QUIRKS, encoding="utf-8") as handle:
            self.assertIn("fill_national(", handle.read())


if __name__ == "__main__":
    unittest.main()


class TestPlan(unittest.TestCase):
    """Which listed accounts get a login -- and why the others do not."""

    def _ba(self, name, iban=None, number=None, account="1000 - Ledger",
            company="Example Company", account_type="Darlehen", disabled=0):
        return {"name": name, "iban": iban, "bank_account_no": number,
                "account": account, "company": company,
                "account_type": account_type, "disabled": disabled}

    def _listed(self, *segments):
        return upd_accounts.from_store(upd_accounts.to_store(
            upd_accounts.listed_accounts(_connection(*segments))))

    def test_stored_and_read_back(self):
        listed = self._listed(_hiupd(LOAN_NUMBER, account_type=40))
        self.assertEqual(listed[0]["account_number"], LOAN_NUMBER)
        self.assertEqual(listed[0]["kind"], "Loan")
        self.assertNotIn("allowed", listed[0])
        self.assertEqual(upd_accounts.from_store("not json"), [])
        self.assertIsNone(upd_accounts.to_store([]))

    def test_found_by_iban_becomes_a_loan_login(self):
        listed = self._listed(_hiupd("0532013000", iban=GIRO_IBAN,
                                     account_type=40))
        rows = upd_accounts.plan(listed, [self._ba("BA-1", iban=GIRO_IBAN)])
        self.assertEqual(rows[0]["status"], "add")
        self.assertEqual(rows[0]["iban"], GIRO_IBAN)
        self.assertEqual(rows[0]["bank_account"], "BA-1")
        self.assertEqual(rows[0]["account_kind"], "Loan")
        self.assertEqual(rows[0]["erpnext_account"], "1000 - Ledger")

    def test_found_by_number_takes_the_iban_of_the_bank_account(self):
        listed = self._listed(_hiupd("0532013000", account_type=0))
        rows = upd_accounts.plan(listed, [
            self._ba("BA-1", iban=GIRO_IBAN, account_type="Aval")])
        self.assertEqual(rows[0]["status"], "add")
        self.assertEqual(rows[0]["iban"], GIRO_IBAN)
        self.assertEqual(rows[0]["account_kind"], "Guarantee / Credit Line")

    def test_found_by_account_number_alone_needs_an_iban(self):
        listed = self._listed(_hiupd(LOAN_NUMBER, account_type=40))
        rows = upd_accounts.plan(listed, [
            self._ba("BA-2", number="00" + LOAN_NUMBER)])
        self.assertEqual(rows[0]["status"], "no_iban")
        self.assertEqual(rows[0]["bank_account"], "BA-2")

    def test_the_bank_iban_wins_when_the_bank_account_has_none(self):
        listed = self._listed(_hiupd(LOAN_NUMBER, iban=LOAN_IBAN))
        rows = upd_accounts.plan(listed, [self._ba("BA-2",
                                                   number=LOAN_NUMBER)])
        self.assertEqual(rows[0]["status"], "add")
        self.assertEqual(rows[0]["iban"], LOAN_IBAN)

    def test_reasons_for_no_login(self):
        listed = self._listed(_hiupd("0532013000", iban=GIRO_IBAN))
        cases = [
            ([], "no_bank_account"),
            ([self._ba("A", iban=GIRO_IBAN), self._ba("B", iban=GIRO_IBAN)],
             "ambiguous"),
            ([self._ba("A", iban=GIRO_IBAN, disabled=1)], "disabled"),
            ([self._ba("A", iban=GIRO_IBAN, account=None)],
             "no_ledger_account"),
            ([self._ba("A", iban=GIRO_IBAN, company=None)], "no_company"),
        ]
        for bank_accounts, status in cases:
            rows = upd_accounts.plan(listed, bank_accounts)
            self.assertEqual(rows[0]["status"], status, status)

    def test_an_account_with_a_login_is_left_alone(self):
        listed = self._listed(_hiupd("0532013000", iban=GIRO_IBAN))
        bank_accounts = [self._ba("A", iban=GIRO_IBAN)]
        self.assertEqual(upd_accounts.plan(
            listed, bank_accounts, claimed_ibans=[GIRO_IBAN])[0]["status"],
            "has_login")
        self.assertEqual(upd_accounts.plan(
            listed, bank_accounts, claimed_bank_accounts=["A"])[0]["status"],
            "has_login")

    def test_another_bank_code_is_no_match(self):
        listed = self._listed(_hiupd("0532013000", bank_code="99999999"))
        rows = upd_accounts.plan(listed, [self._ba("A", iban=GIRO_IBAN)])
        self.assertEqual(rows[0]["status"], "no_bank_account")


class TestTheLoginForm(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        base = os.path.join(UTILS, "..", "kefiya", "doctype", "kefiya_login")
        with open(os.path.join(base, "kefiya_login.py"),
                  encoding="utf-8") as handle:
            cls.py = handle.read()
        with open(os.path.join(base, "kefiya_login.js"),
                  encoding="utf-8") as handle:
            cls.js = handle.read()

    def test_creating_needs_post_and_write_rights(self):
        body = self.py.split("    def add_missing_accounts(")[1].split(
            "\n    def ")[0]
        self.assertIn('frappe.has_permission(ptype="write", doc=self,'
                      ' throw=True)', body)
        self.assertIn('frappe.has_permission("Kefiya Login",'
                      ' ptype="create", throw=True)', body)
        self.assertIn('if row["status"] != "add":', body)
        before = self.py.split("    def add_missing_accounts(")[0]
        self.assertTrue(before.rstrip().endswith(
            '@frappe.whitelist(allow_guest=False, methods=["POST"])'))

    def test_the_preview_creates_nothing(self):
        body = self.py.split("    def missing_accounts(")[1].split(
            "\n    def ")[0]
        self.assertNotIn("_new_login(", body)
        self.assertNotIn("insert(", body)

    def test_the_dialog_asks_first(self):
        # The button only reads; creating happens in the dialog's own
        # primary action, for the rows left ticked.
        button = self.js.split('__("Create missing accounts"), function()')[1]
        button = button.split("});\n\t\t\t});")[0]
        self.assertIn('frm.call("missing_accounts")', button)
        self.assertNotIn("add_missing_accounts", button)
        dialog = self.js.split("function kefiya_missing_accounts_dialog(")[1]
        self.assertLess(dialog.index("primary_action()"),
                        dialog.index('method: "add_missing_accounts"'))
        self.assertIn("input.kefiya-missing:checked", dialog)


class TestBalanceOnly(unittest.TestCase):
    """20.12.2026: a loan and two guarantees whose list names HKSAL alone
    were asked for bookings, refused with 9370, and the whole fetch failed --
    the balance the bank would have given included."""

    def test_balance_and_no_bookings(self):
        self.assertTrue(upd_accounts.balance_only({"allowed": {"HKSAL"}}))
        self.assertTrue(upd_accounts.balance_only(
            {"allowed": {"HKSAL", "HKPRO"}}))

    def test_bookings_listed_or_nothing_known(self):
        self.assertFalse(upd_accounts.balance_only(
            {"allowed": {"HKSAL", "HKKAZ"}}))
        self.assertFalse(upd_accounts.balance_only(
            {"allowed": {"HKSAL", "HKCAZ"}}))
        self.assertFalse(upd_accounts.balance_only({"allowed": set()}))
        self.assertFalse(upd_accounts.balance_only(None))
        self.assertFalse(upd_accounts.balance_only({"allowed": {"HKPRO"}}))


class TestTheFetchGoesOn(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(UTILS, "client.py"), encoding="utf-8") as h:
            cls.client = h.read()
        with open(CONTROLLER, encoding="utf-8") as h:
            cls.controller = h.read()

    def _body(self, source, name):
        start = source.index("def {0}(".format(name))
        end = source.find("\ndef ", start + 10)
        return source[start:end]

    def test_bookings_are_not_asked_where_the_bank_keeps_none(self):
        for name in ("get_fints_transactions",
                     "get_fints_pending_transactions",
                     "get_fints_transactions_xml"):
            body = self._body(self.controller, name)
            self.assertLess(
                body.index("self._require_fints_account(reading=True)"),
                body.index("self._refuse_bookings_not_offered()"), name)

    def test_fetch_all_goes_on_with_the_balance(self):
        body = self._body(self.client, "fetch_all")
        branch = body.split("if isinstance(e, BookingsNotOffered):")[1]
        branch = branch.split("_discard_draft_import(kefiya_import.name)\n")[0]
        self.assertIn('"status": "not_offered"', branch)
        self.assertIn("rollback=False", branch)
        self.assertIn("return fetch_extras(", branch)

    def test_the_series_lock_is_let_go_before_the_bank(self):
        """20.12.2026: nine accesses failed with 1205 Lock wait timeout on
        Kefiya Import's naming series, held for a whole bank dialog."""
        body = self._body(self.client, "fetch_all")
        save = body.index("kefiya_import.save()")
        commit = body.index("frappe.db.commit()", save)
        bank = body.index("import_fints_transactions(", save)
        self.assertLess(commit, bank)
        self.assertIn("_discard_draft_import(kefiya_import.name)\n", body)

    def test_a_failed_fetch_leaves_no_draft(self):
        body = self._body(self.client, "_discard_draft_import")
        self.assertLess(body.index("frappe.db.rollback()"),
                        body.index("frappe.delete_doc("))
        self.assertIn('"docstatus") == 0', body)


class TestTheKindFollowsTheBank(unittest.TestCase):
    """20. and 21.12.2026: nineteen kinds corrected by hand, each to what
    the bank's list said. Now the bank's type decides where it is certain."""

    def test_certain_types(self):
        cases = [(1, "Current Account"), (10, "Savings"), (20, "Savings"),
                 (30, "Securities Account"), (40, "Loan"),
                 (42, "Loan"), (50, "Credit Card")]
        for bank_type, kind in cases:
            self.assertEqual(upd_accounts.login_kind_from_bank(
                bank_type, "Current Account" if kind != "Current Account"
                else "Loan"), kind, bank_type)

    def test_unsure_types_change_nothing(self):
        for bank_type in (0, 70, 80, 90, None, "x"):
            self.assertIsNone(upd_accounts.login_kind_from_bank(
                bank_type, "Current Account"), bank_type)

    def test_what_only_a_person_can_tell_stays(self):
        self.assertIsNone(upd_accounts.login_kind_from_bank(
            42, "Guarantee / Credit Line"))
        self.assertIsNone(upd_accounts.login_kind_from_bank(
            90, "Cooperative Shares"))

    def test_right_already_is_no_change(self):
        self.assertIsNone(upd_accounts.login_kind_from_bank(40, "Loan"))

    def test_it_runs_on_every_read(self):
        with open(CONTROLLER, encoding="utf-8") as handle:
            source = handle.read()
        keep = source.split("def _keep_listed_accounts(")[1].split(
            "\n    def ")[0]
        self.assertIn("account_kind.follow_the_bank(", keep)
