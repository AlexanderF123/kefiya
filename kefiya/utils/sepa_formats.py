# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""What a bank takes as a SEPA format, for one kind of order -- one record.

Which pain.001 a bank accepts is not always what its own list (HISPAS /
HIIPZS) says. comdirect listed only the long gone pain.001.003.03, refused
pain.001.001.03 with "9210 Sepa-Format nicht mehr gueltig" and .001.09 with
"9050 / 9110 Technischer Fehler" (20./21.12.2026). So what a bank answered
is kept, per bank code and kind of order, and decides the next attempt:

- ``refused``: formats the bank turned down,
- ``works``: the format it took after turning another one down.

One record, written once at the end of a send (save), not two keys written
at different moments. The send itself is send_in_turn: at most two
attempts, the second never in a format refused or tried before. The
format is chosen (choose) where the bank's list is known -- inside the
connection, not before it: a fresh client knows no list yet.

Pure apart from the store, which is passed in, so the rule is tested
without a bench.
"""

import json

from kefiya.utils import sepa_descriptor

#: The one record, per bank code and kind of order.
KEY = "kefiya_sepa_formats:{0}:{1}"

#: What the first version kept, in two keys; read once, then superseded.
LEGACY_REFUSED = "kefiya_sepa_refused:{0}:{1}"
LEGACY_WORKS = "kefiya_sepa_works:{0}:{1}"

#: At most this many formats in one send.
MAX_ATTEMPTS = 2


class SepaFormats(object):
    """What one bank answered about the formats for one kind of order."""

    def __init__(self, bank_code, kind, store):
        """
        :param store: object with get(key) -> str|None and set(key, str)
        """
        self.key = KEY.format(str(bank_code or "").strip(), kind)
        self.store = store
        self.changed = False
        self.refused_formats = set()
        self.works = None
        raw = store.get(self.key)
        if raw:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                data = {}
            self.refused_formats = set(data.get("refused") or ())
            self.works = data.get("works") or None
        else:
            legacy = store.get(LEGACY_REFUSED.format(
                str(bank_code or "").strip(), kind)) or ""
            self.refused_formats = {part.strip() for part in legacy.split(",")
                                    if part.strip()}
            self.works = store.get(LEGACY_WORKS.format(
                str(bank_code or "").strip(), kind)) or None

    def choose(self, listed, tried=()):
        """The format for the next attempt, or None where none is left.

        First attempt: the one that worked, unless refused since; else what
        the bank's list and the refusals give (sepa_descriptor.schema_for),
        which always names one. A further attempt: only a format neither
        refused nor tried in this send.

        :param listed: the formats the bank lists for this kind of order
        :param tried: the formats already sent in this send
        """
        tried = set(tried or ())
        if not tried and self.works in sepa_descriptor.PREFERENCE \
                and self.works not in self.refused_formats:
            return self.works
        blocked = self.refused_formats | tried
        if not tried:
            return sepa_descriptor.schema_for(listed, blocked)
        return sepa_descriptor.next_after(blocked, listed)

    def refused(self, schema):
        """The bank refused this format for this kind of order."""
        if schema and schema not in self.refused_formats:
            self.refused_formats.add(schema)
            if self.works == schema:
                self.works = None
            self.changed = True

    def worked(self, schema):
        """The bank took this format after refusing another."""
        if schema and self.works != schema:
            self.works = schema
            self.refused_formats.discard(schema)
            self.changed = True

    def save(self):
        """Write the record, if anything changed. Answers whether it did."""
        if not self.changed:
            return False
        self.store.set(self.key, json.dumps(
            {"refused": sorted(self.refused_formats), "works": self.works}))
        self.changed = False
        return True


class GlobalStore(object):
    """The store on the instance: a global default, one row per record."""

    def get(self, key):
        import frappe
        try:
            return frappe.db.get_global(key)
        except Exception:
            return None

    def set(self, key, value):
        """Never raises: noting a format must not turn a send into an
        error, nor hide the bank's refusal."""
        import frappe
        try:
            frappe.db.set_global(key, value)
        except Exception:
            frappe.log_error(title="Kefiya: SEPA formats could not be kept",
                             message=frappe.get_traceback())


def for_order(bank_code, instant_payment=False, scheduled=False, store=None):
    """The record for this bank and this kind of order."""
    return SepaFormats(
        bank_code, sepa_descriptor.order_kind(instant_payment, scheduled),
        store or GlobalStore())


def send_in_turn(known, send):
    """Send, and on a refused format once more in the next, at most twice.

    :param known: the SepaFormats record; noted here, saved by the caller
    :param send: callable(tried) -> (result, schema); ``tried`` are the
        formats already sent in this send, ``schema`` the one this attempt
        went in. Raises fints_errors.FormatRefused where the bank refused
        the format; the refusal carries the schema sent and the bank's list.
    :return: the result of the attempt the bank took
    :raises FormatRefused: the last attempt's, when none was taken -- after
        noting what the bank answered
    """
    from kefiya.utils.fints_errors import FormatRefused

    tried = []
    while True:
        try:
            result, schema = send(list(tried))
        except FormatRefused as refusal:
            if refusal.named:
                known.refused(refusal.schema)
            if refusal.schema:
                tried.append(refusal.schema)
            if not refusal.schema or len(tried) >= MAX_ATTEMPTS \
                    or not known.choose(refusal.listed, tried):
                raise
            continue
        if tried:
            # The first did not go, this one did: both are kept.
            known.refused(tried[0])
            known.worked(schema)
        return result
