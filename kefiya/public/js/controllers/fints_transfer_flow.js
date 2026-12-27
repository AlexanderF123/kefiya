// Copyright (c) 2026, Phamos GmbH and contributors
// For license information, please see license.txt

/**
 * Shared outgoing-transfer flow: what to do with the bank's answer.
 *
 * Used by both entry points -- a transfer raised from a Payment Request and a
 * free-entry Kefiya Transfer -- so the money-moving dialogs stay identical
 * rather than drifting apart in two copies.
 *
 * The TAN box is the shared one (kefiya.interactive.transfer_tan), opened
 * once per challenge: from the prompt the server sends along in its answer,
 * or from the live connection, whichever comes first. A box of its own here
 * was once a mandatory TAN field over the top of it, for procedures that
 * produce no code to type -- so a decoupled release opens none.
 */
function kefiya_handle_transfer_response(frm, msg) {
    // Every outcome goes into the one session window (kefiya.progress.say),
    // none into a window of its own -- one window per transfer.
    const say = kefiya.progress.say.bind(kefiya.progress);
    if (!msg) {
        say(__("No response from server."), "", "error");
        return;
    }
    if (msg.status === "submitted") {
        say(__("Transfer submitted."), "", "ok");
        frm.reload_doc();
    } else if (msg.status === "kept_here") {
        // Over today's limit as a dated transfer: kept here and sent on its
        // date instead. Nothing went to the bank.
        say(__("Kept here until its date"), msg.message || "", "warn");
        frm.reload_doc();
    } else if (msg.status === "tan_required") {
        // Nothing to open. The server published the release box before it
        // answered -- the same box the collective fetch uses, which shows the
        // bank's own challenge picture and closes itself when the release
        // lands. This file used to build a SECOND box on top of it, with a
        // mandatory TAN field even for a decoupled procedure that produces no
        // code. Two boxes for one question, and only one of them could ever
        // be right.
        // Pressed Send again while the bank still waits for the release:
        // said in full, then waited for once more -- not "Transfer failed".
        say(msg.still_waiting && msg.message
            ? msg.message : __("The bank asks for a release."), "", "warn");
        // A TAN to type (photoTAN): the box comes with the answer, not only
        // over the live connection, which delivered nothing on 18.12.2026.
        if (!msg.decoupled && msg.prompt && kefiya.interactive
                && kefiya.interactive.transfer_tan) {
            kefiya.interactive.transfer_tan(frm, msg.prompt);
        }
        // A decoupled release is confirmed in the banking app. Nobody asked
        // the bank afterwards whether it had been, so this form asks -- in
        // later requests -- and the server marks the order sent.
        if (msg.decoupled && kefiya.await_release) {
            kefiya.await_release({
                login: msg.docname, names: [frm.doc.name],
                scope: frm.doc.name,
                done: function (status, message, how) {
                    // Joined a wait already under way: that one says it.
                    if (how && how.joined) { frm.reload_doc(); return; }
                    if (status === "submitted") {
                        say(__("Released in the banking app. Transfer submitted."), "",
                            "ok");
                    } else if (status === "error") {
                        say(__("Release failed"), message || "", "error");
                    } else {
                        say(__("Still waiting for the release"),
                            __("The bank has not reported the release. Check your online banking before sending again."),
                            "warn");
                    }
                    frm.reload_doc();
                }
            });
        }
    } else if (msg.status === "vop_mismatch") {
        kefiya_prompt_vop_release(frm, msg.docname, msg.vop_result);
    } else if (msg.outcome_unknown) {
        // The bank may have executed it already: only a person who looked
        // can say that it did not.
        frappe.confirm(frappe.utils.escape_html(msg.message || "") + "<br><br><b>"
            + __("I looked in the online banking: the bank did NOT execute it. Send again?")
            + "</b>", function () {
                kefiya_send_transfer(frm, true);
            });
    } else if (msg.not_due_yet) {
        // Kept here for a later day: offered to pay it today instead of
        // naming the field to change by hand.
        kefiya_offer_pay_now(frm, msg);
    } else if (msg.over_funds && kefiya.funds_way_out) {
        // Not covered by the account: a dated transfer is offered on the
        // spot, and sent again once the date is set.
        kefiya.funds_way_out(msg, {
            resend: function () {
                kefiya_send_transfer(frm);
            },
            changed: function () { frm.reload_doc(); }
        });
    } else {
        say(__("Transfer failed"), msg.message || __("Unknown error"),
            "error");
    }
}

/**
 * Send this transfer and hand the answer to kefiya_handle_transfer_response.
 *
 * silent: a refusal the server throws ("Von der Bank abgelehnt") is said in
 * the session window like every other outcome, not in Frappe's error box on
 * top of it.
 */
function kefiya_send_transfer(frm, checked) {
    frappe.call({
        method: "kefiya.utils.client.submit_kefiya_transfer",
        args: { transfer_name: frm.doc.name,
                user_scope: frm.docname, confirmed: 1,
                checked_at_bank: checked ? 1 : 0 },
        freeze: true,
        freeze_message: __("Sending to bank..."),
        silent: true,
        callback: function (r) {
            kefiya_handle_transfer_response(frm, r && r.message);
        },
        error: function (r) {
            kefiya.progress.failed(__("Not sent"), r);
            frm.reload_doc();
        },
    });
}

/**
 * Verification of Payee mismatch: the bank could not confirm that the payee
 * name belongs to the IBAN. No money has moved. The order is parked
 * server-side and can only continue through this box, after a human compared
 * the payee against the underlying document -- a VoP mismatch is exactly what
 * a payment diversion (redirected invoice) looks like, so it is never waved
 * through.
 *
 * The box itself is kefiya.vop_prompt, in the bundle. It used to live here,
 * and this file is included into doctype JS rather than bundled -- so the
 * outgoing-payments page could not reach it and reported a parked order as
 * sent. One box, both callers.
 */
function kefiya_prompt_vop_release(frm, kefiya_login, answer) {
    kefiya.vop_prompt({
        login: kefiya_login,
        scope: frm.docname,
        answer: answer,
        onResult: function (msg) {
            kefiya_handle_transfer_response(frm, msg);
        }
    });
}



/**
 * "Is due on ... and is managed here": offer to pay it today. On a yes the
 * execution date becomes today (kefiya.utils.client.pay_now) and the order
 * is sent through the usual confirmed path -- limit, funds and TAN checked
 * exactly as on its day.
 */
function kefiya_offer_pay_now(frm, msg) {
    frappe.confirm(
        frappe.utils.escape_html(msg.message || "") + "<br><br><b>"
            + __("Pay it today instead?") + "</b>",
        function () {
            frappe.call({
                method: "kefiya.utils.client.pay_now",
                args: { transfer_names: JSON.stringify(msg.names || [frm.doc.name]) },
                freeze: true,
            }).then(function (r) {
                const res = (r && r.message) || {};
                if (res.status !== "ok") {
                    kefiya.progress.say(__("Not changed"), res.message || "",
                        "error");
                    return;
                }
                kefiya_send_transfer(frm);
            });
        });
}
