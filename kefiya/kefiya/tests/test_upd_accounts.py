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
