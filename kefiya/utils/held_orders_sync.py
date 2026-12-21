# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Die Terminliste der Bank ist massgeblich fuer "Bei der Bank".

Ein terminierter Auftrag ("Scheduled at Bank") liegt bei der Bank bis zu
seinem Tag. Wird er dort geloescht -- im Online-Banking, am Schalter --,
wusste kefiya davon nichts: der Abruf baute die Vorschau aus der Liste der
Bank (HKCSB) neu auf und setzte ihren Eintrag auf "Storniert", der Auftrag
selbst blieb "Bei der Bank". Am 21.12.2026 standen so zwei Auftraege ueber
10.000 und 24.000 EUR in der Liste, die die Bank laengst nicht mehr hatte.

Jetzt gleicht jeder Abruf, der die Liste wirklich bekommen hat, die
Auftraege "Bei der Bank" desselben Zugangs damit ab:

- in der Liste gefunden: bleibt, und bekommt die Auftragsnummer der Bank,
  wenn sie ihm fehlte;
- ganz verschwunden: wird storniert, mit einem Vermerk warum;
- nur teilweise da, oder nicht eindeutig: bleibt, wie er ist.

Nur Auftraege, deren Tag noch kommt. Was heute oder frueher faellig war,
verschwindet aus der Liste, weil die Bank es AUSGEFUEHRT hat -- das ist das
Gegenteil von geloescht. Und nur Auftraege, die schon eine Weile bei der
Bank liegen: ein eben gesendeter steht vielleicht noch nicht darin.

Der Abgleich hier ist rein; nur apply() fasst die Datenbank an.
"""

import datetime

#: So lange muss ein Auftrag schon "Bei der Bank" stehen, bevor sein Fehlen
#: in der Liste etwas bedeutet.
MIN_AGE = datetime.timedelta(minutes=30)


def _cents(value):
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        return None


def _iban(value):
    return str(value or "").replace(" ", "").upper()


def _day(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _key(day, amount, iban):
    return (_day(day), _cents(amount), _iban(iban))


def plan(held, listed, now):
    """Was mit den Auftraegen "Bei der Bank" geschehen soll.

    :param held: Auftraege eines Zugangs, je {"name", "execution_date",
        "bank_task_id", "modified", "rows": [{"amount", "recipient_iban"}]}
    :param listed: was die Bank haelt, je {"planned_date", "amount",
        "counterparty_iban", "task_id"} (scheduled_transfers.items_from)
    :param now: datetime, ab wann "heute" und "eine Weile" gerechnet wird
    :return: {"cancel": [name], "link": {name: task_id}, "kept": [name]}
    """
    today = now.date()
    by_task = {}
    open_keys = []
    for item in listed or []:
        task_id = item.get("task_id")
        if task_id:
            by_task.setdefault(str(task_id), []).append(item)
        open_keys.append(_key(item.get("planned_date"), item.get("amount"),
                              item.get("counterparty_iban")))

    result = {"cancel": [], "link": {}, "kept": []}
    for order in held or []:
        day = _day(order.get("execution_date"))
        modified = order.get("modified")
        if day is None or day <= today:
            continue
        if modified is None or now - modified < MIN_AGE:
            continue

        task_id = str(order.get("bank_task_id") or "")
        if task_id:
            if task_id in by_task:
                result["kept"].append(order["name"])
            else:
                result["cancel"].append(order["name"])
            continue

        keys = [_key(day, row.get("amount"), row.get("recipient_iban"))
                for row in order.get("rows") or []]
        if not keys or any(None in key[:2] or not key[2] for key in keys):
            continue
        found = [key for key in keys if key in open_keys]
        if len(found) == len(keys):
            # Present. Each match is used up, so two equal orders need two
            # equal entries in the list to both count as present.
            for key in found:
                open_keys.remove(key)
            result["kept"].append(order["name"])
            tasks = {str(item.get("task_id")) for item in listed
                     if item.get("task_id") and _key(
                         item.get("planned_date"), item.get("amount"),
                         item.get("counterparty_iban")) in keys}
            if len(tasks) == 1:
                result["link"][order["name"]] = tasks.pop()
        elif not found:
            result["cancel"].append(order["name"])
    return result


def apply(kefiya_login, listed):
    """Den Abgleich fuer einen Zugang ausfuehren. Nur nach einem Abruf, der
    die Liste der Bank wirklich bekommen hat -- eine Ablehnung oder ein
    Lesefehler kommen hier nie an.

    :return: {"cancelled": [name], "linked": n}
    """
    import frappe
    from frappe import _
    from frappe.utils import now_datetime

    held = frappe.get_all(
        "Kefiya Transfer",
        filters={"kefiya_login": kefiya_login, "docstatus": 1,
                 "status": "Scheduled at Bank"},
        fields=["name", "execution_date", "bank_task_id", "modified"])
    for order in held:
        order["rows"] = frappe.get_all(
            "Kefiya Transfer Item", filters={"parent": order["name"]},
            fields=["amount", "recipient_iban"])

    decided = plan(held, listed, now_datetime())

    for name, task_id in decided["link"].items():
        frappe.db.set_value("Kefiya Transfer", name, "bank_task_id", task_id,
                            update_modified=False)

    cancelled = []
    for name in decided["cancel"]:
        try:
            doc = frappe.get_doc("Kefiya Transfer", name)
            doc.flags.ignore_permissions = True
            doc.cancel()
            doc.add_comment("Info", _(
                "Cancelled automatically: the bank no longer holds this"
                " dated transfer (it is gone from the bank's list of dated"
                " transfers)."))
            cancelled.append(name)
        except Exception:
            frappe.log_error(
                title="Kefiya: dated transfer gone at the bank, not cancelled",
                message=frappe.get_traceback(),
                reference_doctype="Kefiya Transfer", reference_name=name)
    return {"cancelled": cancelled, "linked": len(decided["link"])}
