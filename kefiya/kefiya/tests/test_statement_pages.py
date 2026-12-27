# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""A statement the bank delivers in pages arrives whole -- or not at all.

The answers are real python-fints segments, so the joined data also passes the
library's own field checks.
"""

import contextlib
import datetime
import inspect
import unittest

from fints.formals import ReportPeriod2
from fints.models import SEPAAccount
from fints.segments.statement import HIEKA4, HKEKA4

from kefiya.utils import statement_pages

ACCOUNT = SEPAAccount(iban="DE89999999990001111111", bic="TESTDE00XXX",
                      accountnumber="1111111", subaccount=None, blz="99999999")
DAY = datetime.date


def page(data, end=DAY(2026, 12, 28)):
    return HIEKA4(
        statement_period=ReportPeriod2(
            start_date=DAY(2026, 10, 30), end_date=end),
        data=data)


class Said:
    def __init__(self, code, text="", parameters=None):
        self.code, self.text = code, text
        self.parameters = parameters or []


class Answer:
    def __init__(self, segments, touchdown=None, said=()):
        self.segments = segments
        self.said = list(said)
        if touchdown:
            self.said.append(Said("3040", "more", [touchdown]))

    def response_segments(self, ref, *args, **kwargs):
        return iter(self.segments)

    def responses(self, ref, code=None):
        return iter([s for s in self.said if code in (None, s.code)])


class Connection:
    """The bank: one prepared answer per request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def _get_dialog(self):
        return contextlib.nullcontext("dialog")

    def _find_highest_supported_command(self, *classes):
        return HKEKA4

    def _send_with_possible_retry(self, dialog, segment, resume):
        self.asked.append(segment)
        answer = self.answers.pop(0)
        return resume(segment, answer) if isinstance(answer, Answer) \
            else answer


class TestAllPagesAreFetched(unittest.TestCase):

    def test_the_rest_is_asked_for_with_the_touchdown_point(self):
        bank = Connection(
            Answer([page(b":20:A\r\n:60F:x\r\n:61:one\r\n:86:first")], "p2"),
            Answer([page(b":61:two\r\n:86:second")], "p3"),
            Answer([page(b":62F:end\r\n-")]))
        got = statement_pages.fetch_statement(bank, ACCOUNT)
        self.assertEqual([s.touchdown_point for s in bank.asked],
                         [None, "p2", "p3"])
        self.assertEqual(
            bytes(got.data),
            b":20:A\r\n:60F:x\r\n:61:one\r\n:86:first\r\n"
            b":61:two\r\n:86:second\r\n:62F:end\r\n-")

    def test_every_page_is_asked_for_the_same_statement(self):
        bank = Connection(Answer([page(b"%PDF-1")], "p2"),
                          Answer([page(b"rest")]))
        got = statement_pages.fetch_statement(bank, ACCOUNT, 7, 2026)
        self.assertEqual([(s.statement_number, s.statement_year)
                          for s in bank.asked], [(7, 2026)] * 2)
        self.assertEqual(bytes(got.data), b"%PDF-1rest")

    def test_one_page_stays_as_it_is(self):
        only = page(b":20:A\r\n-")
        bank = Connection(Answer([only]))
        self.assertIs(statement_pages.fetch_statement(bank, ACCOUNT), only)
        self.assertEqual(len(bank.asked), 1)

    def test_the_period_reaches_to_the_last_page(self):
        bank = Connection(
            Answer([page(b"a", DAY(2026, 11, 2))], "p2"),
            Answer([page(b"b", DAY(2026, 12, 28))]))
        got = statement_pages.fetch_statement(bank, ACCOUNT)
        self.assertEqual(got.statement_period.start_date, DAY(2026, 10, 30))
        self.assertEqual(got.statement_period.end_date, DAY(2026, 12, 28))


class TestHalfAStatementIsNotAStatement(unittest.TestCase):

    def test_nothing_to_collect(self):
        self.assertIsNone(
            statement_pages.fetch_statement(Connection(Answer([])), ACCOUNT))

    def test_a_missing_page_is_an_error(self):
        bank = Connection(Answer([page(b"a")], "p2"),
                          Answer([], said=[Said("9010", "refused")]))
        with self.assertRaises(statement_pages.IncompleteStatement):
            statement_pages.fetch_statement(bank, ACCOUNT)

    def test_a_bank_going_round_in_circles_is_stopped(self):
        bank = Connection(*[Answer([page(b"a")], "same") for _ in range(9)])
        with self.assertRaises(statement_pages.IncompleteStatement):
            statement_pages.fetch_statement(bank, ACCOUNT)
        self.assertEqual(len(bank.asked), 2)

    def test_a_tan_request_on_a_later_page_is_handed_on(self):
        challenge = object()
        bank = Connection(Answer([page(b"a")], "p2"), challenge)
        self.assertIs(
            statement_pages.fetch_statement(bank, ACCOUNT), challenge)


class TestThePagesAreJoined(unittest.TestCase):

    def test_a_page_cut_inside_a_line_is_not_broken_up(self):
        self.assertEqual(
            statement_pages.join_data([b":86:Exam", b"ple\r\n", b":61:x"]),
            b":86:Example\r\n:61:x")


class TestTheLibraryStillReadsOnePageOnly(unittest.TestCase):

    def test_the_reason_for_this_module(self):
        """Once the library follows the touchdown point itself, this module
        can go."""
        from fints.client import FinTS3Client

        self.assertNotIn("touchdown",
                         inspect.getsource(FinTS3Client.get_statement))


if __name__ == "__main__":
    unittest.main()
