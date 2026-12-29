# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Scalable Capital: what its answers mean -- without frappe.

Scalable speaks no FinTS. It runs an official service for assistants and
programs (Model Context Protocol, JSON-RPC over HTTPS, OAuth with PKCE), and
this module knows its answers: which tools may be called at all, how an answer
is unpacked, and which booking a transaction makes. scalable.py asks and
writes. Kept apart so the decisions run in a test without a bench or an
account.

The rules:

* **Reading only.** The same service places orders. READ_TOOLS is the whole
  list of what kefiya calls; anything else is refused before it is sent.
* **Only settled entries.** A filled order settles days later under the same
  id. Booked early, a later correction would never reach the books.
* **Nothing is guessed.** What is not understood -- a cancellation, crypto, an
  unknown kind, a sign that contradicts the side -- is held back and counted
  by reason, so it shows in the summary instead of as a wrong booking.
* **The transaction id is the reference**, so an overlapping window books
  nothing twice, and two equal amounts on one day stay two bookings.

The amount of a trade is the total after fees, negative for a purchase
(29.12.2026, from the published output schema and programs that use it; not
yet measured on an account of ours, which is why a contradicting sign is held
back rather than corrected).
"""

import base64
import datetime
import hashlib
import hmac
import json
import secrets
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

BASE = "https://mcp.scalable.capital"
RESOURCE = BASE + "/mcp"
SCOPE = "openid profile offline_access"

#: Scalable registers loopback addresses and a list of approved services only.
#: Nothing listens here: the browser shows an error page after the login, and
#: its address -- which carries the one-time code -- is pasted into the form.
REDIRECT_URI = "http://127.0.0.1:8765/callback"

#: Everything kefiya ever calls. Orders, savings plans, watchlists and alerts
#: are missing on purpose.
READ_TOOLS = frozenset((
    "list_accessible_portfolios",
    "get_portfolio_cash_breakdown",
    "list_portfolio_transactions",
    "get_overnight_summary",
    "list_overnight_transactions",
))

#: Offered only when the access level in the Scalable profile allows trading.
TRADING_TOOLS = frozenset((
    "submit_buy_order", "submit_sell_order", "submit_savings_plan",
    "cancel_order",
))

BROKER = "Broker Cash"
OVERNIGHT = "Overnight Savings"

#: Prefixes of the reference written on every booking. Apart per kind: a
#: transfer between the two is one booking on each side.
PREFIX = "SCALABLE-"
PREFIXES = {BROKER: PREFIX, OVERNIGHT: PREFIX + "ON-"}

SETTLED = "SETTLED"
#: Will never move the balance.
DEAD = frozenset(("CANCELLED", "REJECTED", "EXPIRED"))

MONEY_IN = frozenset(("DEPOSIT", "CASH_TRANSFER_IN"))
MONEY_OUT = frozenset(("WITHDRAWAL", "CASH_TRANSFER_OUT"))

#: Outcomes of one transaction.
BOOK, OPEN, HELD, IGNORED = "book", "open", "held", "ignored"

BERLIN = ZoneInfo("Europe/Berlin")


class AnswerError(ValueError):
    """The service answered, and the answer is an error or not readable."""

    def __init__(self, code, message=""):
        super().__init__("{0}: {1}".format(code, message) if message
                         else str(code))
        self.code = str(code)


# --------------------------------------------------------------------------
# Login
# --------------------------------------------------------------------------

def new_login():
    """State and PKCE verifier of one login attempt."""
    return {"state": secrets.token_urlsafe(32),
            "verifier": secrets.token_urlsafe(64)}


def challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def authorization_url(client_id, login):
    return BASE + "/authorize?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "state": login["state"],
        "code_challenge": challenge(login["verifier"]),
        "code_challenge_method": "S256",
        "resource": RESOURCE,
        "scope": SCOPE,
    })


def code_from(address, state):
    """The one-time code out of the address the browser ended on.

    :raises AnswerError: "refused" when Scalable reports an error, "no_code"
        when the address is another one, "wrong_state" when it belongs to
        another login attempt.
    """
    query = parse_qs(urlsplit((address or "").strip()).query)

    def first(name):
        return (query.get(name) or [""])[0]

    if not hmac.compare_digest(first("state").encode("utf-8"),
                               (state or "").encode("utf-8")):
        raise AnswerError("wrong_state" if first("state") else "no_code")
    if first("error"):
        raise AnswerError("refused", first("error")[:80])
    if not first("code"):
        raise AnswerError("no_code")
    return first("code")


# --------------------------------------------------------------------------
# Answers
# --------------------------------------------------------------------------

def message_of(text):
    """The JSON-RPC message of an HTTP body: plain JSON or an event stream."""
    text = (text or "").strip()
    candidates = [text]
    if not text.startswith("{"):
        candidates = [line[5:].strip() for line in text.splitlines()
                      if line.startswith("data:")]
    for candidate in reversed(candidates):
        try:
            message = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(message, dict) and (
                "result" in message or "error" in message):
            return message
    raise AnswerError("unreadable")


def result_of(message):
    error = message.get("error")
    if error:
        raise AnswerError((error or {}).get("code") or "error",
                          str((error or {}).get("message") or "")[:200])
    return message.get("result") or {}


def payload_of(result):
    """What a tool returned, or AnswerError with the service's own code."""
    data = result.get("structuredContent")
    if not isinstance(data, dict):
        text = next((part.get("text") for part in result.get("content") or []
                     if part.get("type") == "text"), None)
        try:
            data = json.loads(text or "")
        except ValueError:
            raise AnswerError("tool_error" if result.get("isError")
                              else "unreadable",
                              str(text or "")[:200]) from None
    if not isinstance(data, dict):
        raise AnswerError("unreadable")
    error = data.get("error")
    if error:
        raise AnswerError(error.get("code") or "tool_error",
                          str(error.get("message") or "")[:200])
    if result.get("isError"):
        raise AnswerError("tool_error")
    return data


# --------------------------------------------------------------------------
# Bookings
# --------------------------------------------------------------------------

def money(value):
    """An amount as Decimal rounded to cents, or None."""
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount.quantize(Decimal("0.01")) if amount.is_finite() else None


def day_of(timestamp):
    """The German calendar day of a timestamp, or None.

    The service answers in UTC: 23:30 UTC in summer is already the next day
    here, and at the end of a year that is the next year.
    """
    try:
        moment = datetime.datetime.fromisoformat(
            str(timestamp or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(BERLIN).date()


def as_iso(day):
    """Lower bound of a query: the start of this German day, in UTC."""
    start = datetime.datetime.combine(day, datetime.time(), tzinfo=BERLIN)
    return start.astimezone(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _booking(record, kind, amount, parts):
    text = []
    for part in parts:
        part = str(part or "").strip()
        if part and part not in text:
            text.append(part)
    return {"date": day_of(record.get("lastEventAt")).isoformat(),
            "amount": float(amount),
            "description": " / ".join(text),
            "counterparty": "",
            "iban": None,
            "currency": record.get("currency"),
            "reference": PREFIXES[kind] + str(record["id"])}


def _cash(record, kind, transaction_type, raw_amount, isin):
    movement = str(transaction_type or "").upper()
    if not movement:
        return HELD, "no type"
    amount = money(raw_amount)
    if amount is None:
        return HELD, "no amount"
    if not amount:
        return IGNORED, None
    if (movement in MONEY_IN and amount < 0) or (
            movement in MONEY_OUT and amount > 0):
        return HELD, "sign"
    return BOOK, _booking(record, kind, amount, (
        movement, record.get("description"), isin and "ISIN " + isin))


def _trade(record, kind):
    trade = record.get("security") or {}
    side = str(trade.get("side") or "").upper()
    amount = money(trade.get("amount"))
    if amount is None:
        return HELD, "no amount"
    if not amount:
        # An exchange or a split: shares move, money does not.
        return IGNORED, None
    if side not in ("BUY", "SELL"):
        return HELD, "no side"
    if (side == "BUY") != (amount < 0):
        return HELD, "sign"
    quantity = str(trade.get("quantity") or "").lstrip("-")
    return BOOK, _booking(record, kind, amount, (
        side, record.get("description"),
        trade.get("isin") and "ISIN " + trade["isin"],
        quantity and "x " + quantity))


def decide(record, kind):
    """What one transaction becomes.

    :param record: one element of ``transactions``
    :param kind: BROKER or OVERNIGHT
    :return: (BOOK, entry), (HELD, reason), (OPEN, None) or (IGNORED, None)
    """
    # Shares carried in or out: a value, but no movement on the cash account.
    if kind == BROKER and record.get("kind") == "non_trade_security":
        return IGNORED, None

    status = str(record.get("status") or "").upper()
    if status in DEAD:
        return IGNORED, None
    if not record.get("id"):
        return HELD, "no id"
    if not status:
        return HELD, "no status"
    if status != SETTLED:
        return OPEN, None
    if record.get("isCancellation"):
        return HELD, "cancellation"
    if day_of(record.get("lastEventAt")) is None:
        return HELD, "no date"
    if not record.get("currency"):
        return HELD, "no currency"

    if kind == OVERNIGHT:
        return _cash(record, kind, record.get("cashTransactionType"),
                     record.get("amount"), record.get("relatedIsin"))
    if record.get("kind") == "cash":
        cash = record.get("cash") or {}
        return _cash(record, kind, cash.get("transactionType"),
                     cash.get("amount"), cash.get("relatedIsin"))
    if record.get("kind") == "security":
        return _trade(record, kind)
    return HELD, "kind {0}".format(record.get("kind") or "unknown")


def sort_out(records, kind):
    """All transactions of a window, each id once.

    :return: {"entries": [...], "open": int, "ignored": int,
        "held": {reason: count}, "resume": date or None} -- ``resume`` is the
        day of the oldest transaction that is not finished. The next run has
        to start there: an entry that settles weeks later would otherwise lie
        before its window.
    """
    out = {"entries": [], "open": 0, "ignored": 0, "held": {}, "resume": None}
    seen = set()
    for record in records:
        key = record.get("id")
        if key and key in seen:
            continue
        seen.add(key)
        what, detail = decide(record, kind)
        if what == BOOK:
            out["entries"].append(detail)
        elif what == IGNORED:
            out["ignored"] += 1
        else:
            if what == OPEN:
                out["open"] += 1
            else:
                out["held"][detail] = out["held"].get(detail, 0) + 1
            day = day_of(record.get("lastEventAt"))
            if day and (out["resume"] is None or day < out["resume"]):
                out["resume"] = day
    out["entries"].sort(key=lambda entry: entry["date"])
    return out
