# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""A message stands once in the session window.

21.12.2026: a refusal of the bank stood twice -- in the status line above the
log and as the log's last line. The status line names the state only.
"""

import os
import unittest

HIER = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HIER, "..", "..", "public", "js", "controllers",
                      "fints_progress_log.js")


class TestOnce(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(SOURCE, encoding="utf-8") as handle:
            cls.js = handle.read()

    def test_the_status_line_never_repeats_a_message(self):
        self.assertNotIn("this.$status.text(message)", self.js)
        self.assertNotIn("last.message : ", self.js)
        self.assertEqual(self.js.count("this.$status.text("), 1)

    def test_it_names_the_state(self):
        state = self.js.split("show_state: function () {")[1].split(
            "\n\t},")[0]
        for text in ('"Finished."', '"Stopped with an error -- see below."',
                     '"In progress..."', '"Starting..."'):
            self.assertIn(text, state)
