// Copyright (c) 2026, Phamos GmbH and contributors
// For license information, please see license.txt

frappe.ui.form.on("Kefiya Scalable Connection", {
	setup: function (frm) {
		frappe.realtime.on("kefiya_scalable_done", function (data) {
			if (!data || data.name !== frm.doc.name) return;
			frappe.msgprint({
				title: __("Scalable fetch finished"),
				message: frappe.utils.escape_html(data.summary || "").replace(/\n/g, "<br>"),
			});
			frm.reload_doc();
		});
	},

	refresh: function (frm) {
		// The accounts come from Scalable; a row added by hand has no account behind it.
		frm.set_df_property("accounts", "cannot_add_rows", true);
		if (frm.is_new()) return;
		const signed_in = frm.doc.connection_state === "Signed In";

		frm.set_intro("");
		if (frm.doc.trading_allowed) {
			frm.set_intro(__("This login could also place orders. Kefiya only reads. Set the access level in your Scalable profile to read-only and sign in again."), "orange");
		}

		const sign_in = frm.add_custom_button(__("Sign in at Scalable"), () => start_sign_in(frm));
		if (!signed_in) {
			sign_in.addClass("btn-primary");
			return;
		}

		frm.add_custom_button(__("Load accounts"), () =>
			call(frm, "load_accounts", {}, __("Asking Scalable …")).then((r) => {
				const m = r.message;
				if (!m) return;
				const lines = [__("{0} accounts found, {1} added.", [m.found, m.added])].concat(m.notes || []);
				frappe.msgprint(lines.map(frappe.utils.escape_html).join("<br>"));
				frm.reload_doc();
			}));
		frm.add_custom_button(__("Dry run"), () =>
			call(frm, "dry_run", {}, __("Looking, writing nothing …"))
				.then((r) => r.message && show_dry_run(r.message)));
		frm.add_custom_button(__("Fetch now"), () =>
			call(frm, "fetch_now", {}).then((r) => r.message && frappe.show_alert({
				message: __("The fetch runs in the background."), indicator: "blue" }, 8)));
	},
});

function call(frm, method, args, message) {
	// Unsaved rows would be ignored by the server and lost on reload.
	const saved = frm.is_dirty() ? frm.save() : Promise.resolve();
	return saved.then(() => frappe.call({
		method: "kefiya.utils.scalable." + method,
		args: Object.assign({ name: frm.doc.name }, args),
		freeze: !!message,
		freeze_message: message,
	}));
}

function start_sign_in(frm) {
	call(frm, "start_sign_in", {}, __("Asking Scalable …")).then((r) => {
		if (!r.message) return;
		const esc = frappe.utils.escape_html;
		const dialog = new frappe.ui.Dialog({
			title: __("Sign in at Scalable"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<ol>
						<li>${__("In your Scalable profile under Security, Agentic Investing, enable access with the level read-only.")}</li>
						<li><a href="${esc(r.message.url)}" target="_blank" rel="noopener noreferrer"><b>${__("Open the Scalable sign-in")}</b></a></li>
						<li>${__("After signing in, the browser shows a page that cannot be opened. That is expected.")}</li>
						<li>${__("Copy the whole address from the address line of that page and paste it here.")}</li>
					</ol>`,
				},
				{ fieldtype: "Small Text", fieldname: "address", label: __("Address of that page"), reqd: 1 },
			],
			primary_action_label: __("Finish sign-in"),
			primary_action: (values) => {
				call(frm, "finish_sign_in", { address: values.address }, __("Asking Scalable …")).then((answer) => {
					if (!answer.message) return;
					dialog.hide();
					frappe.show_alert({ message: __("Signed in at Scalable."), indicator: "green" }, 8);
					frm.reload_doc();
				});
			},
		});
		dialog.show();
	});
}

function show_dry_run(result) {
	const esc = frappe.utils.escape_html;
	const amount = (value) => (value === null || value === undefined ? "–" : esc(format_currency(value, "EUR")));
	const blocks = result.accounts.map((a) => {
		if (a.error) return `<h5>${esc(a.title || "")}</h5><p class="text-danger">${esc(a.error)}</p>`;
		const sample = a.sample.map((s) =>
			`<tr><td>${esc(frappe.datetime.str_to_user(s.date))}</td><td>${esc(s.description)}</td>`
			+ `<td class="text-right">${amount(s.amount)}</td></tr>`).join("");
		return `<h5>${esc(a.title || "")} → ${esc(a.bank_account)}</h5>
			<p>${__("Balance at Scalable")}: <b>${amount(a.balance)}</b><br>
			${__("Not explained by bookings")}: <b>${amount(a.difference)}</b>
			<span class="text-muted">${__("(zero when fetched from the first day on; otherwise the opening balance and what was not booked)")}</span></p>
			<table class="table table-bordered">${sample}</table>`;
	});
	frappe.msgprint({
		title: __("Dry run: nothing was booked"),
		wide: true,
		message: `<p>${esc(result.summary).replace(/\n/g, "<br>")}</p>${blocks.join("")}`,
	});
}
