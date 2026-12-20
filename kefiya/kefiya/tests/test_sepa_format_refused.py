# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Was die Bank als Schema ablehnt, gilt vor ihrer Liste.

Die comdirect nannte am 20.12.2026 in HISPAS nur pain.001.003.03 und lehnte
eine terminierte Ueberweisung in pain.001.001.03 ab::

    9210 VOP-Auftrag ungueltig.
    9210 Sepa-Format nicht mehr gültig. Bitte Software-Anbieter kontaktieren.
    3945 Freigabe nach VOP-Fehler nicht mehr moeglich.

kefiya merkt sich das je Bank und Auftragsart; der naechste Auftrag, den
der Nutzer selbst sendet, geht in pain.001.001.09. Nichts wird von selbst
noch einmal gesendet.
"""

import os
import unittest

from kefiya.utils import sepa_descriptor as sd

HIER = os.path.dirname(os.path.abspath(__file__))
CONTROLLER = os.path.join(HIER, "..", "..", "utils", "fints_controller.py")

COMDIRECT_LISTE = [
    "urn:iso:std:iso:20022:tech:xsd:pain.001.003.03",
    "urn:iso:std:iso:20022:tech:xsd:pain.001.003.03.xsd",
]


def _verdict(*lines):
    return {"status": "error", "lines": [
        {"code": code, "text": text, "reference": None, "detail": None}
        for code, text in lines]}


class TestDieAblehnungErkennen(unittest.TestCase):

    def test_die_worte_der_comdirect(self):
        self.assertTrue(sd.format_refused(_verdict(
            ("9210", "VOP-Auftrag ungueltig."),
            ("9210", "Sepa-Format nicht mehr gültig. Bitte Software-Anbieter"
                     " kontaktieren."),
            ("3945", "Freigabe nach VOP-Fehler nicht mehr moeglich."),
        )))

    def test_ein_anderes_9210_ist_keine_schemafrage(self):
        self.assertFalse(sd.format_refused(_verdict(
            ("9210", "VOP-Auftrag ungueltig."),
            ("9210", "Gueltigkeit des VOP-Auftrags abgelaufen."),
        )))

    def test_derselbe_text_mit_anderem_code_zaehlt_nicht(self):
        self.assertFalse(sd.format_refused(_verdict(
            ("3060", "Sepa-Format nicht mehr gültig."))))

    def test_nichts_ist_nichts(self):
        self.assertFalse(sd.format_refused(None))
        self.assertFalse(sd.format_refused({}))


class TestDasSchemaDanach(unittest.TestCase):

    def test_ohne_ablehnung_bleibt_alles_wie_es_war(self):
        self.assertEqual(sd.schema_for(COMDIRECT_LISTE), sd.PAIN_001_03)

    def test_nach_der_ablehnung_von_03_kommt_09(self):
        self.assertEqual(
            sd.schema_for(COMDIRECT_LISTE, refused={sd.PAIN_001_03}),
            sd.PAIN_001_09)

    def test_auch_wenn_die_liste_03_nennt(self):
        self.assertEqual(
            sd.schema_for(["urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"],
                          refused={sd.PAIN_001_03}),
            sd.PAIN_001_09)

    def test_beide_abgelehnt_dann_die_liste(self):
        self.assertEqual(
            sd.schema_for(COMDIRECT_LISTE,
                          refused={sd.PAIN_001_03, sd.PAIN_001_09}),
            sd.PAIN_001_03)

    def test_der_name_fuer_09_ohne_eintrag_der_bank(self):
        self.assertEqual(
            sd.choose(COMDIRECT_LISTE, schema=sd.PAIN_001_09,
                      default=sd.default_for(sd.PAIN_001_09)),
            sd.URN_PAIN_001_09)

    def test_die_auftragsarten(self):
        self.assertEqual(sd.order_kind(), sd.KIND_TRANSFER)
        self.assertEqual(sd.order_kind(scheduled=True), sd.KIND_SCHEDULED)
        self.assertEqual(sd.order_kind(instant_payment=True), sd.KIND_INSTANT)


class TestDerController(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(CONTROLLER, encoding="utf-8") as handle:
            cls.source = handle.read()

    def _body(self, name):
        start = self.source.index("    def {0}(".format(name))
        end = self.source.find("\n    def ", start + 10)
        return self.source[start:end]

    def test_die_auftragsart_wird_mitgegeben(self):
        self.assertIn("self._pain_descriptor(\n"
                      "                instant_payment,"
                      " scheduled=scheduled)", self.source)

    def test_die_ablehnungen_entscheiden_mit(self):
        body = self._body("_pain_descriptor")
        self.assertIn("self._refused_schemas(self.sepa_kind)", body)
        self.assertIn("schema_for(supported, refused)", body)

    def test_gemerkt_wird_vor_der_meldung(self):
        body = self._body("_refuse_a_refused_order")
        self.assertLess(body.index("self._remember_refused_schema()"),
                        body.index("frappe.throw("))
        self.assertIn("sepa_descriptor.format_refused(verdict)", body)

    def test_das_merken_ueberlebt_das_zuruecksetzen(self):
        body = self._body("_remember_refused_schema")
        self.assertIn("frappe.db.after_rollback.add(write_again)", body)
        self.assertIn("frappe.db.commit()", body)

    def test_es_wird_nichts_erneut_gesendet(self):
        body = self._body("_remember_refused_schema")
        for verb in ("sepa_transfer(", "_send_scheduled_transfer(",
                     "send_tan(", "_send_with_possible_retry("):
            self.assertNotIn(verb, body)


if __name__ == "__main__":
    unittest.main()
