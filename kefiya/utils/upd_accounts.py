# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""The bank's full account list (HIUPD), not only its SEPA list (HKSPA).

kefiya found an account only in the SEPA list the bank sends for HKSPA. That
list holds what can send and receive SEPA payments: giro accounts. Loans,
savings, fixed deposits, building-society contracts and the like are not in
it -- yet the bank names every one of them in the account information it
sends at logon (UPD, segment HIUPD), with the account number and, where
there is one, the IBAN. Other FinTS clients read balance and statements of
those accounts through that list, addressing them by account number. Seen on
18.12.2026 at a Sparkasse access: loans and other accounts of one login
failed with "No FinTS account matching IBAN" while another client showed
them on the same access.

Only for reading. Nothing here is used on a path that sends money: an
account that is not in the SEPA list cannot take a SEPA order, and the
controller hands these accounts out for balance and statements only.

This module imports neither frappe nor the controller, so the tests load it
without a bench; python-fints is imported only where a segment is filled.
"""

#: FinTS "Kontoart" ranges (FinTS 3.0, Formals, HIUPD), first digit pair.
ACCOUNT_KINDS = (
    (1, 9, "Giro account"),
    (10, 19, "Savings account"),
    (20, 29, "Fixed deposit"),
    (30, 39, "Securities account"),
    (40, 49, "Loan"),
    (50, 59, "Credit card"),
    (60, 69, "Fund account"),
    (70, 79, "Building society"),
    (80, 89, "Insurance"),
    (90, 99, "Other"),
)

#: What a read of balance or bookings needs the bank to allow.
READ_SEGMENTS = ("HKSAL", "HKKAZ", "HKCAZ")


def plain_number(value):
    """An account number without spaces and leading zeros, or ''."""
    return str(value or "").replace(" ", "").strip().lstrip("0")


def clean_iban(value):
    return str(value or "").replace(" ", "").upper()


def national_number_of(iban):
    """The account number inside a German IBAN, without leading zeros."""
    iban = clean_iban(iban)
    if iban.startswith("DE") and len(iban) == 22:
        return plain_number(iban[12:])
    return ""


def bank_code_of_iban(iban):
    iban = clean_iban(iban)
    if iban.startswith("DE") and len(iban) == 22:
        return iban[4:12]
    return ""


def kind_of(account_type):
    """The FinTS account type as words, or ''."""
    try:
        number = int(account_type)
    except (TypeError, ValueError):
        return ""
    for low, high, label in ACCOUNT_KINDS:
        if low <= number <= high:
            return label
    return ""


def listed_accounts(connection):
    """Every account the bank names on HIUPD, as plain dicts.

    :return: list of {"iban", "account_number", "subaccount", "bank_code",
        "account_type", "kind", "product", "currency", "allowed"} -- allowed
        is the set of five-letter codes the bank lists for the account; an
        empty set means it listed none, which is unknown, not "nothing".
        Empty when the bank sent no HIUPD.
    """
    upd = getattr(connection, "upd", None)
    if not upd or not getattr(upd, "segments", None):
        return []

    accounts = []
    for seg in upd.find_segments("HIUPD"):
        info = getattr(seg, "account_information", None)
        identifier = getattr(info, "bank_identifier", None) if info else None
        allowed = set()
        for entry in (getattr(seg, "allowed_transactions", None) or []):
            code = str(getattr(entry, "transaction", "") or "").strip()
            if code:
                allowed.add(code.upper()[:5])
        account_type = getattr(seg, "account_type", None)
        accounts.append({
            "iban": clean_iban(getattr(seg, "iban", None)) or None,
            "account_number": str(getattr(info, "account_number", "") or "")
            if info else "",
            "subaccount": str(getattr(info, "subaccount_number", "") or "")
            if info else "",
            "bank_code": str(getattr(identifier, "bank_code", "") or ""),
            "account_type": account_type,
            "kind": kind_of(account_type),
            "product": str(getattr(seg, "account_product_name", "") or ""),
            "currency": str(getattr(seg, "account_currency", "") or ""),
            "allowed": allowed,
        })
    return accounts


def find(accounts, iban):
    """The listed account an IBAN names, or None.

    By IBAN first; then by the account number inside a German IBAN, where the
    bank code must match too if the bank names one. Several hits by number
    with nothing to tell them apart are no hit: guessing an account is how a
    loan's balance ends up on the wrong ledger.
    """
    wanted = clean_iban(iban)
    if not wanted:
        return None
    for account in accounts or []:
        if account.get("iban") and account["iban"] == wanted:
            return account

    number = national_number_of(wanted)
    if not number:
        return None
    bank_code = bank_code_of_iban(wanted)
    hits = [
        account for account in accounts or []
        if plain_number(account.get("account_number")) == number
        and (not account.get("bank_code") or account["bank_code"] == bank_code)
    ]
    if len(hits) == 1:
        return hits[0]
    # The same number with and without sub-account: the one without is the
    # account itself.
    bare = [a for a in hits if not plain_number(a.get("subaccount"))]
    return bare[0] if len(bare) == 1 else None


def readable(account):
    """Whether the bank lets this account be read (balance or bookings)."""
    allowed = account.get("allowed") or set()
    if not allowed:
        return True  # nothing listed: unknown, so ask and let the bank say
    return any(code in allowed for code in READ_SEGMENTS)


def mask_number(value):
    """The last four digits of an account number, nothing more."""
    value = plain_number(value)
    if not value:
        return "?"
    return "***" + value[-4:] if len(value) > 4 else value


def describe(accounts, wanted_iban=None):
    """One line per listed account, masked, for a message or the Error Log.

    Account number (last four digits), sub-account, kind, and which of the
    reads the bank allows. The account that was looked for is marked.
    """
    number = national_number_of(wanted_iban)
    lines = []
    for account in accounts or []:
        allowed = account.get("allowed") or set()
        reads = [code for code in READ_SEGMENTS if code in allowed]
        parts = [mask_number(account.get("account_number"))]
        if plain_number(account.get("subaccount")):
            parts.append("/" + plain_number(account["subaccount"]))
        parts.append(" ")
        parts.append(account.get("kind") or "type {0}".format(
            account.get("account_type") if account.get("account_type")
            is not None else "?"))
        parts.append(", IBAN" if account.get("iban") else ", no IBAN")
        if reads:
            parts.append(", " + "/".join(reads))
        elif allowed:
            parts.append(", no read allowed")
        else:
            parts.append(", nothing listed")
        if number and plain_number(account.get("account_number")) == number:
            parts.append("  <-- the account looked for")
        lines.append("".join(parts))
    return lines


def fill_national(segment, account):
    """Put account number, sub-account and bank code into a KTI1 without IBAN.

    python-fints fills the international account (KTI1: HKSAL7, HKKAZ7,
    HKCAZ1) from IBAN and BIC only. For an account the bank lists without an
    IBAN that leaves nothing to address it by. The national part is what the
    spec offers for that case.

    Only a KTI1 that carries neither an IBAN nor an account number is
    touched, and only with an account that has a number and a bank code.

    :return: True if the segment was changed
    """
    kti = getattr(segment, "account", None)
    if kti is None or type(kti).__name__ != "KTI1" or account is None:
        return False
    if str(getattr(kti, "iban", "") or "").strip() \
            or getattr(kti, "account_number", None):
        return False
    number = str(getattr(account, "accountnumber", "") or "").strip()
    bank_code = str(getattr(account, "blz", "") or "").strip()
    if not number or not bank_code:
        return False

    from fints.formals import BankIdentifier
    kti.account_number = number
    subaccount = getattr(account, "subaccount", None)
    if subaccount:
        kti.subaccount_number = subaccount
    kti.bank_identifier = BankIdentifier(
        country_identifier=BankIdentifier.COUNTRY_ALPHA_TO_NUMERIC["DE"],
        bank_code=bank_code)
    # No IBAN means no BIC either: the national form stands alone.
    kti.bic = None
    return True
