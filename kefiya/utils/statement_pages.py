# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""One electronic statement (HKEKA), with every page the bank has of it.

A bank may answer HKEKA in pages: the first answer carries response code 3040
and a touchdown point, and the rest comes only when asked again with it. The
library's get_statement() sends the request once and keeps the first HIEKA
segment, so everything after the first page was lost without a word.

Measured on 27.12.2026 at a Sparkasse: the MT940 files of three accounts all
ended after exactly 100 bookings, inside a page and without a closing balance,
while the bookings of the same period went on. A fourth account, with fewer
than 100 bookings, was complete.

A statement is filed whole or not at all. Half a statement looks like a
statement, and the next fetch would find it on file and never ask again.
"""

import re

from kefiya.utils import bank_held_orders

#: Far above any real statement (100 bookings a page), and an end for a bank
#: that would hand out touchdown points for ever.
MAX_PAGES = 200

_MT940_FIELD = re.compile(rb"^:\d{2}[A-Z]?:")


class IncompleteStatement(Exception):
    """The bank announced a further page and did not deliver it."""


def fetch_statement(connection, account, number=None, year=None,
                    file_format=None):
    """Like the library's get_statement(), but with all pages.

    :return: the HIEKA segment with the data of all pages, None where the
        bank has no statement, or a NeedTANResponse
    :raises IncompleteStatement: where a page after the first one is missing
    """
    from fints.segments.statement import HKEKA3, HKEKA4, HKEKA5

    pages = []
    asked = set()

    with connection._get_dialog() as dialog:
        hkeka = connection._find_highest_supported_command(
            HKEKA3, HKEKA4, HKEKA5)

        def request(touchdown=None):
            return hkeka(
                account=hkeka._fields["account"].type.from_sepa_account(
                    account),
                statement_format=file_format,
                statement_number=number,
                statement_year=year,
                touchdown_point=touchdown,
            )

        def resume(command_seg, response):
            # The first segment of each answer, as the library reads it: a
            # second one would be another statement, not another page.
            segment = next(
                iter(response.response_segments(command_seg, "HIEKA")), None)
            if segment is None:
                if not pages:
                    return None
                raise IncompleteStatement(
                    "no data for page {0} of the statement ({1})".format(
                        len(pages) + 1,
                        "; ".join(str(r) for r in bank_held_orders.refusals(
                            response, command_seg)) or "no reason given"))
            pages.append(segment)

            touchdown = bank_held_orders.touchdown_of(response, command_seg)
            if not touchdown:
                return join_segments(pages)
            if touchdown in asked or len(pages) >= MAX_PAGES:
                raise IncompleteStatement(
                    "the bank keeps announcing further pages after page"
                    " {0}".format(len(pages)))
            asked.add(touchdown)
            return connection._send_with_possible_retry(
                dialog, request(touchdown), resume)

        return connection._send_with_possible_retry(
            dialog, request(), resume)


def join_segments(segments):
    """The first segment, carrying the data and the period of all of them."""
    first = segments[0]
    if len(segments) == 1:
        return first
    first.data = join_data([bytes(s.data or b"") for s in segments])

    # The pages may each name their own part of the period.
    period = first.statement_period
    ends = [s.statement_period.end_date for s in segments
            if s.statement_period and s.statement_period.end_date]
    if period and ends:
        period.end_date = max(ends)
    return first


def join_data(parts):
    """The pages as one document.

    Byte for byte, except where an MT940 page ends without a line break and
    the next one starts with a field: ":61:" is only a field at the start of
    a line.
    """
    joined = b""
    for part in parts:
        if (joined and not joined.endswith((b"\n", b"\r"))
                and _MT940_FIELD.match(part)):
            joined += b"\r\n"
        joined += part
    return joined
