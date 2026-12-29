# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


#: Written by kefiya.utils.scalable with db.set_value, past this document.
MACHINE_FIELDS = (
	"connection_state", "signed_in_by", "trading_allowed", "client_id",
	"token_expires_at", "last_run_on", "last_run_summary",
)


class KefiyaScalableConnection(Document):
	def validate(self):
		self.keep_what_the_fetch_wrote()
		self.check_accounts()

	def keep_what_the_fetch_wrote(self):
		"""A form opened before a sign-in or a fetch must not undo it on save."""
		if self.is_new():
			return
		stored = frappe.db.get_value(self.doctype, self.name, MACHINE_FIELDS, as_dict=True)
		self.update(stored or {})

		before = {row.name: row for row in frappe.get_all(
			"Kefiya Scalable Account", filters={"parent": self.name},
			fields=["name", "account_type", "external_id", "bank_account", "fetch_from", "fetched_until"],
			limit_page_length=0)}
		for row in self.accounts:
			old = before.get(row.name)
			if not old:
				continue
			row.account_type = old.account_type
			row.external_id = old.external_id
			row.fetched_until = old.fetched_until
			# Another Bank Account, or an earlier first day: from the beginning.
			earlier = row.fetch_from and old.fetch_from and getdate(row.fetch_from) < getdate(old.fetch_from)
			if earlier or row.bank_account != old.bank_account:
				row.fetched_until = None

	def check_accounts(self):
		used = set()
		for row in self.accounts:
			if row.enabled and not (row.account_type and row.bank_account and row.fetch_from):
				frappe.throw(_(
					"Row {0}: enter the Bank Account and the first day to fetch before activating it."
				).format(row.idx))
			if not row.bank_account:
				continue
			# Two accounts in one Bank Account: neither balance could ever match.
			if row.bank_account in used or frappe.db.exists("Kefiya Scalable Account", {
				"bank_account": row.bank_account, "parent": ["!=", self.name]
			}):
				frappe.throw(_("Row {0}: {1} is already assigned to another Scalable account.").format(
					row.idx, row.bank_account))
			used.add(row.bank_account)
