# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""One window per transfer (21.12.2026).

The session window carried the progress; the result, a refusal, a server
error and "still waiting" each opened a box of their own, and Frappe added
its error box on top. Now every outcome of a send is a line in the session
window, and the send calls are silent so Frappe opens nothing of its own.
"""

import os
import unittest

JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                  "public", "js", "controllers")


def _read(name):
    with open(os.path.join(JS, name), encoding="utf-8") as handle:
        return handle.read()


class TestOneWindow(unittest.TestCase):

    def test_the_session_window_takes_outcomes(self):
        log = _read("fints_progress_log.js")
        self.assertIn("say: function (title, text, kind) {", log)
        self.assertIn("failed: function (title, r) {", log)

    def test_no_box_of_its_own_after_a_send(self):
        flow = _read("fints_transfer_flow.js")
        self.assertNotIn("frappe.msgprint", flow)
        self.assertNotIn("frappe.show_alert", flow)
        tan = _read("tan_prompt.js")
        answer = tan.split("function answerTransferTan(")[1].split(
            "\n    }\n")[0]
        self.assertNotIn("frappe.msgprint", answer)
        self.assertIn("silent: true,", answer)

    def test_the_sends_are_silent(self):
        flow = _read("fints_transfer_flow.js")
        send = flow.split("function kefiya_send_transfer(")[1]
        self.assertIn("silent: true,", send)
        self.assertIn('kefiya.progress.failed(__("Not sent"), r);', send)
        outbox = _read("payment_outbox.js")
        hand = outbox.split("function handToBank(")[1].split("\n\t}\n")[0]
        self.assertIn("silent: true,", hand)

    def test_the_payee_check_is_asked_in_the_session_window(self):
        vop = _read("vop_prompt.js")
        self.assertNotIn("new frappe.ui.Dialog", vop)
        self.assertIn("progress.prompt(", vop)

    def test_the_wait_does_not_close_the_window(self):
        tan = _read("tan_prompt.js")
        box = tan.split("function waitingBox(")[1].split("\n    }\n")[0]
        self.assertNotIn("kefiya.progress.hide()", box)
