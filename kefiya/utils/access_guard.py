# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""One bank access, one conversation: a send and a fetch never side by side.

A bank access (BLZ and online-banking login) is ONE identity at the bank, and
the bank keeps one dialog for it. Every Kefiya Login of that access shares it
-- fifteen Sparkasse accounts on one access on the instance measured here.

Measured on 16.12.2026, twice the same day. An instant transfer was waiting
for its release in the banking app while a fetch ran on another account of
the same access:

* 15:22:44 release requested, 15:22:42 the collective fetch on a sibling
  account of the same access; 15:23:03 the bank answered the release with
  "9800 Dialog abgebrochen / 9010 Die angegebene Bankreferenz/Dialog-ID ist
  nicht gueltig". The order was not executed.
* 11:29:55 release requested while the fetch after sending ran on a sibling
  account. The bank DID execute the order, but its answer to the release was
  lost with the dialog: kefiya said "not reported", and only the statement
  showed at 11:48 that the money had gone -- the state that invites a second
  send.

So the two keep out of each other's way, per access:

* A send leaves a mark on its access (note_send_activity) just before it
  contacts the bank and every time the release is asked after, and takes it
  away when that request ends (clear_send_activity). Between two asks the
  release is parked on the login; a parked release younger than
  RELEASE_OPEN_MINUTES holds the access as well (parked_release_on_access).
  A fetch that finds either leaves the access alone
  (send_activity_on_access) and says so -- for a release in the banking
  app, with the login, so the page can show the release and collect it.

Measured on 22.12.2026: the mark was set before the limit and funds checks
and never taken away. A send the page refused, and one that had long gone
through, kept every account of the access from being fetched for five
minutes after -- "Nicht abgerufen", with nothing waiting for anybody.
* A send that finds a fetch running on its access (fetch_running_on_access)
  does not start; it says to send again when the fetch is done. Nothing has
  gone to the bank at that point.

The mark lives in Redis with a lifetime: a send that dies without clearing it
blocks fetches for minutes, not for good.
"""

import hashlib

import frappe
from frappe import _

#: How long a send keeps the access for itself after its last sign of life.
#: A release in the banking app is asked for up to three minutes
#: (awaitRelease ceiling) and every ask renews the mark.
SEND_ACTIVITY_SECONDS = 5 * 60

#: How long a parked release counts as still open. Banks keep a challenge
#: for minutes; past this the send lock has expired too, and a fetch goes
#: ahead.
RELEASE_OPEN_MINUTES = 15


def access_of(login):
    """(blz, fints_login) of a Kefiya Login, or None."""
    if not login:
        return None
    row = frappe.db.get_value(
        "Kefiya Login", login, ["blz", "fints_login"]) or (None, None)
    if not (row[0] and row[1]):
        return None
    return (row[0], row[1])


def logins_of_access(login):
    """Every Kefiya Login on the same access as this one (itself included)."""
    access = access_of(login)
    if not access:
        return [login]
    return frappe.get_all(
        "Kefiya Login",
        filters={"blz": access[0], "fints_login": access[1]},
        pluck="name") or [login]


def _activity_key(access):
    # Hashed: the online-banking login is a credential's half and has no
    # business in a Redis key listing.
    raw = "{0}|{1}".format(access[0], access[1])
    return "kefiya:send_activity:" + hashlib.sha256(
        raw.encode("utf-8")).hexdigest()[:32]


def note_send_activity(login):
    """A send on this login is under way. Never raises."""
    try:
        access = access_of(login)
        if not access:
            return
        frappe.cache().set_value(_activity_key(access), login,
                                 expires_in_sec=SEND_ACTIVITY_SECONDS)
    except Exception:
        pass


def clear_send_activity(login):
    """The send request on this login has ended. Never raises.

    A release it parked holds the access from here (parked_release_on_access).
    """
    try:
        access = access_of(login)
        if not access:
            return
        frappe.cache().delete_value(_activity_key(access))
    except Exception:
        pass


def parked_release_on_access(login):
    """The release the bank still waits for on this login's access, or None.

    A challenge parked on any login of the access less than
    RELEASE_OPEN_MINUTES ago: {"login", "decoupled", "since"}. Never raises;
    in doubt: none.
    """
    try:
        from frappe.utils import add_to_date, now_datetime

        access = access_of(login)
        if not access:
            return None
        rows = frappe.get_all(
            "Kefiya Login",
            filters={"blz": access[0], "fints_login": access[1],
                     "tan_state_updated": (">=", add_to_date(
                         now_datetime(), minutes=-RELEASE_OPEN_MINUTES))},
            fields=["name", "stored_tan_state", "stored_tan_state_decoupled",
                    "tan_state_updated"],
            order_by="tan_state_updated desc")
        for row in rows or ():
            if row.get("stored_tan_state"):
                return {"login": row.get("name"),
                        "decoupled": bool(row.get(
                            "stored_tan_state_decoupled")),
                        "since": str(row.get("tan_state_updated") or "")}
    except Exception:
        return None
    return None


def order_waiting_on_access(login):
    """The order's release in the banking app still open on this access.

    Like parked_release_on_access, but only where an ORDER waits: a new send
    on the access would end the dialog its release belongs to.
    """
    parked = parked_release_on_access(login)
    if not (parked and parked["decoupled"]):
        return None
    from kefiya.utils import parked_order

    try:
        blob = frappe.get_doc("Kefiya Login", parked["login"]).stored_tan_blob
    except Exception:
        return parked  # not readable: rather wait than lose a release
    return parked if parked_order.is_order(blob) else None


def order_waiting_answer(login):
    """What a new send says while another order waits. Nothing was sent."""
    parked = order_waiting_on_access(login)
    if not parked:
        return None
    return {"status": "error", "release_waiting": parked, "message": _(
        "A transfer on this bank access ({0}) is still waiting for its"
        " release in the banking app. A new transfer would end it. Nothing"
        " was sent. Confirm or cancel the waiting one first; after {1}"
        " minutes it no longer counts as waiting.").format(
            parked["login"], RELEASE_OPEN_MINUTES)}


def send_activity_on_access(login):
    """Is a send under way on this login's access? In doubt: no.

    Under way: a send request talking to the bank right now, or a release
    it parked that the bank may still be waiting for.
    """
    try:
        access = access_of(login)
        if not access:
            return False
        if frappe.cache().get_value(_activity_key(access)) is not None:
            return True
    except Exception:
        return False
    return parked_release_on_access(login) is not None


def fetch_running_on_access(login):
    """Does a fetch hold any login of this access right now?"""
    from kefiya.utils import client

    cache = frappe.cache()
    for name in logins_of_access(login):
        if cache.get(cache.make_key(client._fetch_lock_key(name))):
            return True
    return False


def fetch_running_answer(login):
    """What a send says when a fetch holds its access. Nothing was sent."""
    return {"status": "error", "fetch_running": True, "message": _(
        "A fetch is running on this bank access ({0}). The bank keeps one"
        " conversation per access, and a release given now would be lost"
        " with it. Nothing was sent. Send again once the fetch has"
        " finished.").format(login)}


def skipped_for_send(login=None):
    """The fetch summary for an account left alone because of a send.

    Where a release in the banking app is what holds the access, the
    summary names it (``release_waiting``): the page opens the release box
    for it, the person confirms, and the order is collected the way the
    outgoing page collects it.
    """
    summary = {
        "transactions": {"status": "skipped"},
        "skipped": True,
        "message": _(
            "Not fetched -- a transfer on this bank access is being sent."
            " Fetch again once it is sent."),
        "errors": [],
    }
    parked = parked_release_on_access(login) if login else None
    if parked and parked["decoupled"]:
        summary["release_waiting"] = parked
        summary["message"] = _(
            "Not fetched -- a transfer on this bank access is waiting for"
            " its release in the banking app. Confirm it there; the account"
            " is fetched once the bank has it.")
    elif parked:
        summary["message"] = _(
            "Not fetched -- a transfer on this bank access is waiting for"
            " its TAN. Enter it on the outgoing payments page, or fetch"
            " again in {0} minutes.").format(RELEASE_OPEN_MINUTES)
    return summary
