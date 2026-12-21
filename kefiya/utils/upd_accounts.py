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


#: What a read of bookings needs the bank to allow.
BOOKING_SEGMENTS = ("HKKAZ", "HKCAZ")


def balance_only(account):
    """Whether the bank lets this account show its balance and no bookings.

    Only when it lists its allowed reads at all, names HKSAL and neither of
    the booking reads. An empty list is unknown, and unknown is asked.
    """
    allowed = (account or {}).get("allowed") or set()
    if not allowed or "HKSAL" not in allowed:
        return False
    return not any(code in allowed for code in BOOKING_SEGMENTS)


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


# --------------------------------------------------------------------------
# Kept on the login, and turned into logins
# --------------------------------------------------------------------------

#: What kefiya keeps of each listed account. No owner names, no limits: the
#: account and what kind it is, enough to find its Bank Account again.
STORED_KEYS = ("iban", "account_number", "subaccount", "bank_code",
               "account_type", "kind")

#: Kefiya Login "account_kind" for a FinTS account kind.
LOGIN_KIND = {
    "Giro account": "Current Account",
    "Savings account": "Savings",
    "Fixed deposit": "Savings",
    "Securities account": "Securities Account",
    "Fund account": "Securities Account",
    "Loan": "Loan",
    "Credit card": "Credit Card",
}

#: The same from a Bank Account's own type, for what HIUPD leaves open
#: ("Other", "type 0").
BANK_ACCOUNT_KIND = {
    "Darlehen": "Loan",
    "Aval": "Guarantee / Credit Line",
    "Girokonto": "Current Account",
}


#: Kefiya Login "account_kind" for the bank's own FinTS account type
#: (HIUPD "Kontoart"), where the type says it without doubt. Not 70-99
#: (building society, insurance, "other") and not 0 (Sparkassen send it for
#: giro and overnight accounts alike).
BANK_TYPE_KIND = (
    (1, 9, "Current Account"),
    (10, 29, "Savings"),
    (30, 39, "Securities Account"),
    (40, 49, "Loan"),
    (50, 59, "Credit Card"),
    (60, 69, "Securities Account"),
)

#: Kinds only a person can tell: the bank lists a guarantee as a loan (42)
#: or as "other" (90), and cooperative shares as "other" too. Never
#: overwritten by the bank's type.
KEPT_BY_HAND = ("Guarantee / Credit Line", "Cooperative Shares")


def login_kind_from_bank(account_type, current):
    """The kind a login should have by the bank's own word -- or None.

    None where the bank's type says nothing certain, where the login holds
    a kind only a person can tell, or where it is right already.

    Twice in two days the kinds were corrected by hand (20. and 21.12.2026,
    nine and ten logins), each time to what the bank's list had said all
    along: loans kept as current accounts were offered as payers.
    """
    try:
        number = int(account_type)
    except (TypeError, ValueError):
        return None
    if current in KEPT_BY_HAND:
        return None
    for low, high, kind in BANK_TYPE_KIND:
        if low <= number <= high:
            return kind if kind != current else None
    return None


def to_store(accounts):
    """The listed accounts as JSON text for the login, or None if empty."""
    import json

    rows = []
    for account in accounts or []:
        rows.append({key: account.get(key) for key in STORED_KEYS})
    return json.dumps(rows) if rows else None


def from_store(text):
    """What to_store wrote, as a list of dicts. Unreadable is empty."""
    import json

    if not text:
        return []
    try:
        rows = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _bank_account_for(entry, bank_accounts):
    """The Bank Accounts an entry of the list names: by IBAN, else by number.

    By number means the Bank Account's account number, or the number inside
    its German IBAN -- with the bank code checked where both name one.
    """
    iban = clean_iban(entry.get("iban"))
    if iban:
        by_iban = [ba for ba in bank_accounts
                   if clean_iban(ba.get("iban")) == iban]
        if by_iban:
            return by_iban
    number = plain_number(entry.get("account_number"))
    if not number:
        return []
    bank_code = str(entry.get("bank_code") or "")
    hits = []
    for ba in bank_accounts:
        own_iban = clean_iban(ba.get("iban"))
        if own_iban and national_number_of(own_iban) == number:
            if bank_code and bank_code_of_iban(own_iban) \
                    and bank_code_of_iban(own_iban) != bank_code:
                continue
            hits.append(ba)
        elif plain_number(ba.get("bank_account_no")) == number:
            hits.append(ba)
    return hits


def login_kind(entry, bank_account):
    """The account kind a new login gets."""
    kind = LOGIN_KIND.get(entry.get("kind") or "")
    if kind:
        return kind
    return BANK_ACCOUNT_KIND.get(
        (bank_account or {}).get("account_type") or "", "Current Account")


def plan(listed, bank_accounts, claimed_ibans=(), claimed_bank_accounts=()):
    """What a login for each listed account would be -- or why there is none.

    Nothing is created here. A row is "add" only when exactly one Bank
    Account fits, it is not disabled, it has a ledger account, and an IBAN
    is known for it: the bank's, or the Bank Account's own where its number
    is the one the bank lists. Every other row says why not.

    :param listed: from_store() of the login
    :param bank_accounts: dicts with name, iban, bank_account_no, account,
        company, account_type, disabled
    :param claimed_ibans: account IBANs that already have a login
    :param claimed_bank_accounts: Bank Accounts that already have a login
    :return: list of {"number", "kind", "status", "iban", "bank_account",
        "erpnext_account", "account_kind"}
    """
    claimed_ibans = {clean_iban(i) for i in claimed_ibans or () if i}
    claimed_bank_accounts = set(claimed_bank_accounts or ())
    rows = []
    for entry in listed or []:
        row = {
            "number": mask_number(entry.get("account_number")),
            "kind": entry.get("kind") or "",
            "status": "add",
            "iban": None,
            "bank_account": None,
            "erpnext_account": None,
            "account_kind": None,
        }
        rows.append(row)
        bank_iban = clean_iban(entry.get("iban"))
        if bank_iban and bank_iban in claimed_ibans:
            row["status"] = "has_login"
            continue
        hits = _bank_account_for(entry, bank_accounts or [])
        if not hits:
            row["status"] = "no_bank_account"
            continue
        if len(hits) > 1:
            row["status"] = "ambiguous"
            continue
        ba = hits[0]
        row["bank_account"] = ba.get("name")
        if ba.get("name") in claimed_bank_accounts:
            row["status"] = "has_login"
            continue
        own_iban = clean_iban(ba.get("iban"))
        iban = bank_iban or (
            own_iban if national_number_of(own_iban)
            == plain_number(entry.get("account_number")) else "")
        if bank_iban and own_iban and own_iban != bank_iban:
            row["status"] = "iban_differs"
            continue
        if not iban:
            row["status"] = "no_iban"
            continue
        if iban in claimed_ibans:
            row["status"] = "has_login"
            continue
        row["iban"] = iban
        if ba.get("disabled"):
            row["status"] = "disabled"
            continue
        if not ba.get("account"):
            row["status"] = "no_ledger_account"
            continue
        if not ba.get("company"):
            row["status"] = "no_company"
            continue
        row["erpnext_account"] = ba.get("account")
        row["account_kind"] = login_kind(entry, ba)
    return rows
