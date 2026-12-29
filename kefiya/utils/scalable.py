# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Scalable Capital movements as Bank Transactions.

One Kefiya Scalable Connection is one login at Scalable; its table names the
accounts behind it (cash of a broker portfolio, overnight savings) and the
Bank Account each one books to. What an answer means is decided in
scalable_rows; this module asks and writes.

**The login.** kefiya never sees the Scalable password. The user signs in at
Scalable in the browser, and Scalable sends the browser to a loopback address
with a one-time code -- the only kind of address it registers for programs.
Nothing listens there, so the user pastes the address into the form.

**The tokens** lie encrypted in Frappe's password store and in no field of the
form. Every refresh hands out a new refresh token and ends the old one: the
new one is committed before it is used, and one connection is only ever used
by one process at a time (_exclusive). Losing one means signing in again.

**Bookings** are drafts, like every other import, and a dry run comes first.
"""

import datetime
import time
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from kefiya.utils import booking_budget, saldo_historie
from kefiya.utils import scalable_rows as rows

CONNECTION = "Kefiya Scalable Connection"
ACCOUNT = "Kefiya Scalable Account"

CONNECTED, SIGN_IN = "Signed In", "Sign-in Required"

#: Trades settle after about two days; two weeks cover holidays as well.
OVERLAP_DAYS = 14

PAGE_SIZE = 100
#: A guard against a loop. Reached, the run fails instead of booking a part.
MAX_PAGES = 200

#: How long a started login waits for the pasted address.
LOGIN_SECONDS = 15 * 60

#: Refresh this long before the access token ends.
MARGIN_SECONDS = 60


class ScalableError(frappe.ValidationError):
    pass


class SignInRequired(ScalableError):
    pass


# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------

@contextmanager
def _exclusive(name):
    """One process per connection: two refreshes at once end the login."""
    from frappe.utils.file_lock import LockTimeoutError
    from frappe.utils.synchronization import filelock

    try:
        with filelock("kefiya_scalable_" + frappe.scrub(name), timeout=30):
            # A new snapshot: the token another process stored while we
            # waited is invisible to a transaction that began before.
            frappe.db.commit()
            yield
    except LockTimeoutError:
        raise ScalableError(_("Another import is still running. Please try"
                              " again in a few minutes.")) from None


def _secret(name, field):
    from frappe.utils.password import get_decrypted_password

    return get_decrypted_password(CONNECTION, name, field,
                                  raise_exception=False)


def _forget(name):
    from frappe.utils.password import remove_encrypted_password

    for field in ("access_token", "refresh_token"):
        remove_encrypted_password(CONNECTION, name, field)
    frappe.db.set_value(CONNECTION, name, {
        "connection_state": SIGN_IN, "token_expires_at": 0},
        update_modified=False)
    frappe.db.commit()


def _keep(name, answer):
    from frappe.utils.password import set_encrypted_password

    set_encrypted_password(CONNECTION, name, answer["access_token"],
                           "access_token")
    if answer.get("refresh_token"):
        set_encrypted_password(CONNECTION, name, answer["refresh_token"],
                               "refresh_token")
    frappe.db.set_value(CONNECTION, name, {
        "connection_state": CONNECTED,
        "token_expires_at": int(time.time())
        + max(cint(answer.get("expires_in")), 1)}, update_modified=False)
    # Before anything else can fail: the old refresh token is void already.
    frappe.db.commit()


def _post(path, **kwargs):
    """One POST to Scalable. Errors never quote what was sent."""
    import requests

    try:
        return requests.post(rows.BASE + path, timeout=(15, 60),
                             allow_redirects=False, **kwargs)
    except Exception as exc:
        raise ScalableError(_("Scalable could not be reached: {0}").format(
            type(exc).__name__)) from None


def _json(response):
    try:
        data = response.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _token(form):
    """Ask the token endpoint. AnswerError when it refuses for good."""
    response = _post("/token", data=form,
                     headers={"Accept": "application/json"})
    data = _json(response)
    if response.status_code == 200 and data.get("access_token"):
        return data
    if response.status_code in (400, 401):
        raise rows.AnswerError(data.get("error") or response.status_code)
    raise ScalableError(_("Scalable answered {0} to the sign-in.").format(
        response.status_code))


def _sign_in_message():
    return _("Scalable asks for a new sign-in. Open the connection and choose"
             " \"Sign in at Scalable\".")


def _refresh(name):
    refresh_token = _secret(name, "refresh_token")
    client_id = frappe.db.get_value(CONNECTION, name, "client_id")
    if not refresh_token or not client_id:
        raise SignInRequired(_sign_in_message())
    try:
        answer = _token({"grant_type": "refresh_token",
                         "client_id": client_id,
                         "refresh_token": refresh_token,
                         "resource": rows.RESOURCE})
    except rows.AnswerError:
        _forget(name)
        raise SignInRequired(_sign_in_message()) from None
    _keep(name, answer)
    return answer["access_token"]


def _access(name):
    expires = cint(frappe.db.get_value(CONNECTION, name, "token_expires_at"))
    if expires > time.time() + MARGIN_SECONDS:
        token = _secret(name, "access_token")
        if token:
            return token
    return _refresh(name)


# --------------------------------------------------------------------------
# Asking
# --------------------------------------------------------------------------

def _rpc(name, method, params):
    token = _access(name)
    for attempt in (1, 2):
        response = _post("/mcp", json={
            "jsonrpc": "2.0", "id": attempt, "method": method,
            "params": params}, headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/json, text/event-stream"})
        if response.status_code != 401:
            break
        if attempt == 2:
            _forget(name)
            raise SignInRequired(_sign_in_message())
        token = _refresh(name)
    if response.status_code == 429:
        raise ScalableError(_(
            "Scalable refuses further requests for now (too many). Please try"
            " again later."))
    if response.status_code >= 300:
        raise ScalableError(_("Scalable answered {0}.").format(
            response.status_code))
    # requests guesses latin-1 for an event stream without a charset.
    response.encoding = "utf-8"
    return rows.result_of(rows.message_of(response.text))


def call(name, tool, arguments=None):
    """Call one reading tool. Anything else is refused here, unsent."""
    if tool not in rows.READ_TOOLS:
        raise ScalableError(_("{0} is not a reading call. Nothing was sent.")
                            .format(tool))
    return rows.payload_of(_rpc(name, "tools/call", {
        "name": tool,
        "arguments": {k: v for k, v in (arguments or {}).items() if v}}))


def _said(exc):
    """What an AnswerError says to the user."""
    if exc.code == "rate_limited":
        return _("Scalable refuses further requests for now (too many). Please"
                 " try again later.")
    if exc.code in ("auth_required", "auth_invalid"):
        return _sign_in_message()
    return _("Scalable reported: {0}").format(str(exc)[:200])


def _transactions(name, account, start):
    """Every transaction since ``start``, and how many crypto entries."""
    broker = account.account_type == rows.BROKER
    tool = ("list_portfolio_transactions" if broker
            else "list_overnight_transactions")
    base = {"portfolioId" if broker else "savingsAccountId":
            account.external_id,
            "pageSize": PAGE_SIZE, "fromTime": rows.as_iso(start)}
    found, crypto, cursors = [], set(), set()
    cursor = None
    for _page in range(MAX_PAGES):
        answer = call(name, tool, dict(base, cursor=cursor))
        page = answer.get("transactions")
        if page is None:
            raise rows.AnswerError("unreadable")
        found.extend(page)
        for entry in (answer.get("crypto") or {}).get("transactions") or []:
            crypto.add(entry.get("id"))
        cursor = (answer.get("page") or {}).get("nextCursor")
        if not cursor:
            return found, len(crypto)
        if cursor in cursors:
            break
        cursors.add(cursor)
    raise ScalableError(_("Scalable's list does not end. Nothing was booked."))


def _balance(name, account):
    if account.account_type == rows.BROKER:
        answer = call(name, "get_portfolio_cash_breakdown",
                      {"portfolioId": account.external_id})
        value = (answer.get("cash") or {}).get("cashBalance")
    else:
        answer = call(name, "get_overnight_summary",
                      {"savingsAccountId": account.external_id})
        value = (answer.get("summary") or {}).get("balance")
    amount = rows.money(value)
    return None if amount is None else float(amount)


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def _new_ones(bank_account, entries):
    """Which entries are not booked yet, and how many already are.

    First by the transaction id. Then, for bookings from elsewhere (an
    uploaded file), by day and amount -- counted only over bookings that do
    NOT come from here: two order fees of the same amount in one week are two
    bookings, and the first must not make the second look like a duplicate.
    """
    if not entries:
        return [], 0
    days = [getdate(e["date"]) for e in entries]
    margin = datetime.timedelta(days=booking_budget.TOLERANZ_TAGE)
    foreign = []
    for row in frappe.get_all(
            "Bank Transaction",
            filters={"bank_account": bank_account, "docstatus": ["<", 2],
                     "date": ["between", [min(days) - margin,
                                          max(days) + margin]]},
            fields=["date", "deposit", "withdrawal", "reference_number"],
            limit_page_length=0):
        if str(row.get("reference_number") or "").startswith(rows.PREFIX):
            continue
        amount = flt(row.get("deposit")) - flt(row.get("withdrawal"))
        foreign.append((row["date"], int(round(amount * 100))))
    budget = booking_budget.budget_from(foreign)

    new, there = [], 0
    for entry in entries:
        if frappe.db.exists("Bank Transaction", {
                "bank_account": bank_account,
                "reference_number": entry["reference"]}):
            there += 1
        elif booking_budget.consume(budget, entry["date"],
                                    int(round(entry["amount"] * 100))):
            there += 1
        else:
            new.append(entry)
    return new, there


def _booked_total(bank_account):
    total = frappe.db.sql(
        """select coalesce(sum(deposit), 0) - coalesce(sum(withdrawal), 0)
        from `tabBank Transaction`
        where bank_account = %s and docstatus < 2""", (bank_account,))
    return flt(total[0][0]) if total else 0.0


def _store_balance(bank_account, balance):
    """The balance on the Bank Account, as after a FinTS fetch."""
    doc = frappe.get_doc("Bank Account", bank_account)
    if not doc.meta.has_field("custom_account_balance"):
        return
    values = {"custom_account_balance": balance}
    if doc.meta.has_field("custom_balance_as_of"):
        step = saldo_historie.naechster_stand(
            {"balance_at": flt(doc.get("custom_account_balance")),
             "as_of": doc.get("custom_balance_as_of"),
             "previous": doc.get("custom_previous_balance"),
             "previous_as_of": doc.get("custom_previous_balance_as_of")},
            balance, getdate())
        for key, field in (
                ("as_of", "custom_balance_as_of"),
                ("previous", "custom_previous_balance"),
                ("previous_as_of", "custom_previous_balance_as_of")):
            if step.get(key) is not None and doc.meta.has_field(field):
                values[field] = step[key]
    doc.db_set(values, update_modified=True)


def _window_start(account):
    start = getdate(account.fetch_from)
    if account.fetched_until:
        start = max(start, getdate(account.fetched_until)
                    - datetime.timedelta(days=OVERLAP_DAYS))
    return start


def _book(account, entries):
    """Book the entries. :return: (created, failed)"""
    from kefiya.utils import statement_import

    company = frappe.db.get_value("Bank Account", account.bank_account,
                                  "company")
    created = failed = 0
    for entry in entries:
        frappe.db.savepoint("kefiya_scalable")
        try:
            statement_import.create_booking(
                account.bank_account, entry, entry["reference"], company)
            created += 1
        except Exception:
            frappe.db.rollback(save_point="kefiya_scalable")
            failed += 1
            frappe.log_error(title="Kefiya: could not book a Scalable entry",
                             message=frappe.get_traceback())
    return created, failed


def _fetch_account(name, account, dry):
    from frappe.utils.synchronization import filelock

    from kefiya.utils import statement_import

    begun = now_datetime()
    records, crypto = _transactions(name, account, _window_start(account))
    sorted_out = rows.sort_out(records, account.account_type)
    if crypto:
        sorted_out["held"]["crypto"] = crypto

    currency = statement_import.account_currency_of(account.bank_account)
    entries = []
    for entry in sorted_out["entries"]:
        if statement_import.currency_fits(entry["currency"], currency):
            entries.append(entry)
        else:
            held = sorted_out["held"]
            held["currency"] = held.get("currency", 0) + 1

    result = {"title": account.account_title, "bank_account":
              account.bank_account, "new": 0, "already_there": 0,
              "open": sorted_out["open"], "held": sorted_out["held"],
              "failed": 0, "sample": []}

    # Asked before anything is written: a balance that cannot be read must not
    # leave a run half reported.
    balance = _balance(name, account)

    # One import per Bank Account at a time, shared with the file import.
    with filelock("kefiya_statement_import_"
                  + frappe.scrub(account.bank_account), timeout=60):
        frappe.db.commit()
        new, result["already_there"] = _new_ones(account.bank_account, entries)
        result["new"] = len(new)
        result["sample"] = [
            {key: entry[key] for key in ("date", "amount", "description")}
            for entry in new[-5:]]
        if not dry:
            result["new"], result["failed"] = _book(account, new)
            frappe.db.commit()

    # Everything booked against what the bank says is there. An account
    # fetched from its first day on has to come out at zero.
    booked = _booked_total(account.bank_account)
    if dry:
        booked += sum(entry["amount"] for entry in new)
    result["balance"] = balance
    result["difference"] = (None if balance is None
                            else flt(balance - booked, 2))
    if dry:
        return result

    if balance is not None and statement_import.currency_fits("EUR", currency):
        _store_balance(account.bank_account, balance)
    if not result["failed"]:
        until = begun
        if sorted_out["resume"]:
            until = min(until, get_datetime(sorted_out["resume"]))
        frappe.db.set_value(ACCOUNT, account.name, "fetched_until", until,
                            update_modified=False)
    frappe.db.commit()
    return result


def _in_words(result):
    if result.get("error"):
        return "{0}: {1}".format(result["title"], result["error"])
    parts = [_("{0} new, {1} already there").format(
        result["new"], result["already_there"])]
    if result["open"]:
        parts.append(_("{0} not settled yet").format(result["open"]))
    if result["held"]:
        parts.append(_("not booked, please check: {0}").format(", ".join(
            "{0} x {1}".format(count, reason)
            for reason, count in sorted(result["held"].items()))))
    if result["failed"]:
        parts.append(_("{0} could not be booked, see the Error Log").format(
            result["failed"]))
    return "{0}: {1}".format(result["title"], "; ".join(parts))


def fetch_connection(name, dry=True):
    """Fetch every active account of a connection.

    :return: {"dry_run": bool, "accounts": [...], "summary": str}
    """
    results = []
    with _exclusive(name):
        doc = frappe.get_doc(CONNECTION, name)
        active = [a for a in doc.accounts if a.enabled and a.bank_account]
        if not active:
            frappe.throw(_("No account is active. Load the accounts, assign a"
                           " Bank Account and activate them."))
        for account in active:
            try:
                results.append(_fetch_account(name, account, dry))
            except SignInRequired:
                raise
            except rows.AnswerError as exc:
                frappe.db.rollback()
                results.append({"title": account.account_title,
                                "error": _said(exc)})
            except ScalableError as exc:
                frappe.db.rollback()
                results.append({"title": account.account_title,
                                "error": str(exc)})

        summary = "\n".join(_in_words(result) for result in results)
        if not dry:
            frappe.db.set_value(CONNECTION, name, {
                "last_run_on": now_datetime(), "last_run_summary": summary},
                update_modified=False)
            frappe.db.commit()
    return {"dry_run": bool(dry), "accounts": results, "summary": summary}


# --------------------------------------------------------------------------
# What the form calls
# --------------------------------------------------------------------------

def _allowed(name):
    frappe.has_permission(CONNECTION, ptype="write", doc=name, throw=True)


def _login_key(name):
    return "kefiya_scalable_login:{0}:{1}".format(frappe.session.user, name)


@frappe.whitelist(methods=["POST"])
def start_sign_in(name: str):
    """Prepare a login. :return: {"url": where the user signs in}"""
    _allowed(name)
    client_id = frappe.db.get_value(CONNECTION, name, "client_id")
    if not client_id:
        response = _post("/register", json={
            "client_name": "Kefiya",
            "redirect_uris": [rows.REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": rows.SCOPE})
        client_id = _json(response).get("client_id")
        if response.status_code not in (200, 201) or not client_id:
            frappe.throw(_("Scalable did not register Kefiya ({0}).").format(
                response.status_code), ScalableError)
        frappe.db.set_value(CONNECTION, name, "client_id", client_id,
                            update_modified=False)
    login = rows.new_login()
    frappe.cache().set_value(_login_key(name), login,
                             expires_in_sec=LOGIN_SECONDS)
    return {"url": rows.authorization_url(client_id, login)}


@frappe.whitelist(methods=["POST"])
def finish_sign_in(name: str, address: str):
    """Redeem the address the browser ended on after the login."""
    _allowed(name)
    login = frappe.cache().get_value(_login_key(name))
    if not login:
        frappe.throw(_("This sign-in has expired. Please start it again."),
                     ScalableError)
    try:
        code = rows.code_from(address, login["state"])
    except rows.AnswerError as exc:
        frappe.throw({
            "refused": _("Scalable refused the sign-in. Is access enabled in"
                         " your Scalable profile under Security, Agentic"
                         " Investing?"),
            "wrong_state": _("This address belongs to another sign-in. Please"
                             " start again."),
        }.get(exc.code) or _("There is no code in this address. Copy the whole"
                             " address line of the page that could not be"
                             " opened; it begins with {0}.").format(
                                 rows.REDIRECT_URI), ScalableError)

    # A code is valid once, and so is what belongs to it.
    frappe.cache().delete_value(_login_key(name))
    with _exclusive(name):
        try:
            answer = _token({
                "grant_type": "authorization_code",
                "client_id": frappe.db.get_value(CONNECTION, name,
                                                 "client_id"),
                "code": code, "code_verifier": login["verifier"],
                "redirect_uri": rows.REDIRECT_URI,
                "resource": rows.RESOURCE})
        except rows.AnswerError as exc:
            if exc.code == "invalid_client":
                # Registered anew by the next attempt.
                frappe.db.set_value(CONNECTION, name, "client_id", None,
                                    update_modified=False)
                frappe.db.commit()
            frappe.throw(_("Scalable did not accept the code ({0}). Please"
                           " start again.").format(exc.code), ScalableError)
        _keep(name, answer)
        frappe.db.set_value(CONNECTION, name, "signed_in_by",
                            frappe.session.user, update_modified=False)
        frappe.db.commit()
        return {"trading_allowed": _note_access_level(name)}


def _note_access_level(name):
    """Does the login allow more than reading? Stored for the form."""
    try:
        offered = {tool.get("name") for tool in
                   _rpc(name, "tools/list", {}).get("tools") or []}
    except (rows.AnswerError, ScalableError):
        return None
    allowed = bool(offered & rows.TRADING_TOOLS)
    frappe.db.set_value(CONNECTION, name, "trading_allowed", int(allowed),
                        update_modified=False)
    frappe.db.commit()
    return allowed


@frappe.whitelist(methods=["POST"])
def load_accounts(name: str):
    """Add the accounts Scalable names to the table. Removes none."""
    _allowed(name)
    found, notes = [], []
    with _exclusive(name):
        try:
            answer = call(name, "list_accessible_portfolios")
            for number, entry in enumerate(answer.get("portfolios") or [], 1):
                found.append((rows.BROKER, entry.get("portfolioId"),
                              entry.get("displayName")
                              or "Broker {0}".format(number)))
        except rows.AnswerError as exc:
            notes.append(_said(exc))
        try:
            answer = call(name, "get_overnight_summary")
            found.append((rows.OVERNIGHT, answer.get("savingsAccountId"),
                          (answer.get("account") or {}).get("displayName")
                          or rows.OVERNIGHT))
        except rows.AnswerError as exc:
            # No overnight account, or several: the service names none then.
            notes.append(_("Overnight savings: {0}").format(_said(exc)))

        doc = frappe.get_doc(CONNECTION, name)
        known = {(a.account_type, a.external_id) for a in doc.accounts}
        added = 0
        for account_type, external_id, title in found:
            if external_id and (account_type, external_id) not in known:
                doc.append("accounts", {
                    "account_type": account_type, "external_id": external_id,
                    "account_title": title[:140], "enabled": 0})
                added += 1
        if added:
            doc.save()
    return {"found": len(found), "added": added, "notes": notes}


@frappe.whitelist(methods=["POST"])
def dry_run(name: str):
    """What a fetch would book. Writes nothing."""
    _allowed(name)
    return fetch_connection(name, dry=True)


@frappe.whitelist(methods=["POST"])
def fetch_now(name: str):
    """Fetch and book, in the background: years of trades take a while."""
    _allowed(name)
    frappe.enqueue("kefiya.utils.scalable.fetch_in_background", queue="long",
                   timeout=1500, job_id="kefiya_scalable::" + name,
                   deduplicate=True, name=name, user=frappe.session.user)
    return {"started": True}


def fetch_in_background(name, user=None):
    try:
        summary = fetch_connection(name, dry=False)["summary"]
    except Exception as exc:
        frappe.db.rollback()
        summary = _note_failure(name, exc)
    if user:
        frappe.publish_realtime("kefiya_scalable_done", {
            "name": name, "summary": summary}, user=user)


def _note_failure(name, exc):
    """A run that ended early, said on the connection."""
    if isinstance(exc, frappe.ValidationError):
        summary = str(exc)
    else:
        summary = _("Stopped with an error. See the Error Log.")
        frappe.log_error(title="Kefiya: Scalable fetch failed",
                         message=frappe.get_traceback(),
                         reference_doctype=CONNECTION, reference_name=name)
    frappe.db.set_value(CONNECTION, name, {
        "last_run_on": now_datetime(), "last_run_summary": summary},
        update_modified=False)
    frappe.db.commit()
    return summary


def _ask_for_sign_in(name):
    """Tell the person who signed in that it is their turn again."""
    user = frappe.db.get_value(CONNECTION, name, "signed_in_by")
    if not user:
        return
    frappe.get_doc({
        "doctype": "Notification Log", "for_user": user, "type": "Alert",
        "subject": _("Scalable asks for a new sign-in"),
        "document_type": CONNECTION, "document_name": name,
    }).insert(ignore_permissions=True)
    frappe.db.commit()


def fetch_all_connections():
    """Twice a day: every enabled connection that is signed in.

    Twice, because Scalable's documentation names 24 hours without a request
    as the end of a session (for its command line program, 29.12.2026).
    """
    for name in frappe.get_all(CONNECTION, filters={
            "enabled": 1, "connection_state": CONNECTED}, pluck="name"):
        try:
            fetch_connection(name, dry=False)
        except Exception as exc:
            frappe.db.rollback()
            _note_failure(name, exc)
            if isinstance(exc, SignInRequired):
                # Once: the next run skips this connection until then.
                _ask_for_sign_in(name)
