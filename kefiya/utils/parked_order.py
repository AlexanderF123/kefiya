# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""A parked release of a payment is answered by whoever answers it -- only.

A challenge parked on a login is one of two things: the bank wanted the
LOGIN (or a read) released, or it wanted an ORDER released. The controller's
constructor resumed either, for every caller: a fetch, a new send, a look at
the limit.

Measured on 22.12.2026 at a Volksbank account: an instant transfer was
waiting for its release, 18 minutes old. A fetch of the same login started,
was no longer held off (access_guard, 15 minutes), and resumed it. The bank
had dropped the dialog and answered "9800 Fehlender Dialogkontext". Had it
still known the dialog, the fetch would have collected the release and
nobody would have marked the order as sent.

So for an order, a caller that did not come to answer it either leaves it
alone (the bank may still be waiting) or forgets it without asking the bank.
And what became of the order is then open, which the order itself remembers
(release_unclear_since) until the bank or a person has settled it.

No frappe, like release_trigger: checkable without a bench.
"""

from kefiya.utils import release_trigger

#: Requests that only read. Everything else moves money or changes an order
#: at the bank -- a segment nobody listed here counts as an order.
READS = frozenset((
    "HKIDN", "HKSPA", "HKKAZ", "HKCAZ", "HKSAL", "HKTAB", "HKCDB", "HKCSB",
    "HKDBS", "HKEKA", "HKEKP", "HKKAU", "HKWPD", "DKKKU",
))

ANSWER = "answer"
LEAVE = "leave"
FORGET = "forget"


def is_order(blob):
    """Does this parked challenge (NeedTANResponse as stored) release an order?

    One that cannot be read counts as an order: it is then never replayed by
    somebody who did not come to answer it.
    """
    from fints.client import NeedRetryResponse

    try:
        challenge = NeedRetryResponse.from_data(blob)
    except Exception:
        return True
    if getattr(challenge, "command_seg", None) is None:
        return False  # the dialog opening carries no request of its own
    return release_trigger.segment_of(challenge) not in READS


def what_to_do(order, answering, still_open):
    """ANSWER, LEAVE or FORGET a parked challenge.

    :param order: is_order()
    :param answering: the caller came to answer it (send_transfer_tan,
        resolve_tan_interaction)
    :param still_open: young enough that the bank may be waiting for it
    """
    if answering or not order:
        return ANSWER
    return LEAVE if still_open else FORGET


#: The bank's words for "this order was not executed": the TAN was not
#: numeric, the customer cancelled it or it ran out.
REFUSED = frozenset(("9941", "9210"))
#: Words that leave it open whatever else is said: released, handed in
#: already, message out of turn, dialog gone.
OPEN = frozenset(("0900", "9390", "9120", "9800"))


def refused_for_certain(lines):
    """Did the bank clearly say no to the release?

    Everything else -- a broken dialog above all -- is "not known": twice on
    16.12.2026 such an order had been executed.

    :param lines: (code, text, reference) of the last answer
    """
    codes = {str(line[0] or "") for line in (lines or ()) if line}
    return bool(codes & REFUSED) and not codes & OPEN
