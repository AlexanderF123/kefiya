# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Was die Bank als Schema ablehnt, gilt vor ihrer Liste.

Die comdirect nannte am 20.12.2026 in HISPAS nur pain.001.003.03 und lehnte
eine terminierte Ueberweisung in pain.001.001.03 ab::

    9210 VOP-Auftrag ungueltig.
    9210 Sepa-Format nicht mehr gültig. Bitte Software-Anbieter kontaktieren.
    3945 Freigabe nach VOP-Fehler nicht mehr moeglich.

kefiya merkt sich das je Bank und Auftragsart (sepa_formats) und sendet
im selben Vorgang einmal im naechsten Format -- nie in einem, das schon
abgelehnt oder versucht war, und nie mehr als zweimal.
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

    def test_die_comdirect_bekommt_ihre_dk_auspraegung(self):
        """21.12.2026: .001.03 -> 9210, .001.09 -> 9110. Die Liste der
        comdirect nennt nur .003.03, und das bekommt sie."""
        self.assertEqual(sd.schema_for(COMDIRECT_LISTE), sd.PAIN_001_003_03)
        self.assertEqual(
            sd.schema_for(COMDIRECT_LISTE, refused={sd.PAIN_001_03}),
            sd.PAIN_001_003_03)

    def test_eine_liste_ohne_bekanntes_bleibt_bei_03(self):
        self.assertEqual(sd.schema_for([]), sd.PAIN_001_03)
        self.assertEqual(sd.schema_for(["sepade:xsd:pain.008.001.02.xsd"]),
                         sd.PAIN_001_03)

    def test_nach_der_ablehnung_von_03_ohne_liste_kommt_09(self):
        self.assertEqual(sd.schema_for([], refused={sd.PAIN_001_03}),
                         sd.PAIN_001_09)

    def test_auch_wenn_die_liste_03_nennt(self):
        self.assertEqual(
            sd.schema_for(["urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"],
                          refused={sd.PAIN_001_03}),
            sd.PAIN_001_09)

    def test_der_naechste_versuch(self):
        self.assertEqual(sd.next_after({sd.PAIN_001_03}, COMDIRECT_LISTE),
                         sd.PAIN_001_003_03)
        self.assertEqual(
            sd.next_after({sd.PAIN_001_03, sd.PAIN_001_003_03},
                          COMDIRECT_LISTE),
            sd.PAIN_001_09)
        self.assertIsNone(sd.next_after(set(sd.PREFERENCE), COMDIRECT_LISTE))

    def test_der_name_der_dk_auspraegung(self):
        self.assertEqual(
            sd.choose(COMDIRECT_LISTE, schema=sd.PAIN_001_003_03,
                      default=sd.default_for(sd.PAIN_001_003_03)),
            sd.URN_PAIN_001_003_03)

    def test_nur_der_namensraum_wird_getauscht(self):
        xml = ('<Document xmlns="urn:iso:std:iso:20022:tech:xsd:'
               'pain.001.001.03"><CstmrCdtTrfInitn/></Document>')
        self.assertEqual(
            sd.as_dk(xml),
            '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:'
            'pain.001.003.03"><CstmrCdtTrfInitn/></Document>')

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

    def test_gewaehlt_wird_in_der_verbindung(self):
        """Erst dort ist die Liste der Bank bekannt; ein frischer Client
        kennt sie vorher nicht."""
        body = self._body("_pain_descriptor")
        self.assertIn("formats.choose(supported, tried)", body)
        self.assertLess(body.index("self.listed_formats(instant_payment)"),
                        body.index("formats.choose("))

    def test_die_ablehnung_traegt_format_und_liste(self):
        body = self._body("_refuse_a_refused_order")
        self.assertIn('schema=getattr(self, "sepa_schema", None)', body)
        self.assertIn('listed=getattr(self, "sepa_formats_listed", None)',
                      body)

    def test_es_wird_nichts_erneut_gesendet(self):
        """Der Controller sendet einmal; der zweite Versuch ist Sache des
        Aufrufers, auf einer eigenen Verbindung."""
        body = self._body("_refuse_a_refused_order")
        for verb in ("sepa_transfer(", "_send_scheduled_transfer(",
                     "send_tan(", "_send_with_possible_retry(",
                     "set_global("):
            self.assertNotIn(verb, body)


class TestImSelbenSenden(unittest.TestCase):
    """Ein behebbarer Fehler wird gleich behoben (21.12.2026)."""

    @classmethod
    def setUpClass(cls):
        with open(CONTROLLER, encoding="utf-8") as handle:
            cls.controller = handle.read()
        with open(os.path.join(HIER, "..", "..", "utils", "client.py"),
                  encoding="utf-8") as handle:
            cls.client = handle.read()

    def test_die_ablehnung_geht_an_den_aufrufer(self):
        body = self.controller.split("def _refuse_a_refused_order(")[1]
        body = body.split("\n    def ")[0]
        self.assertIn('and getattr(self, "format_chosen_by_caller", False):'
                      "\n            raise FormatRefused(", body)
        self.assertLess(body.index("raise FormatRefused("),
                        body.index("frappe.throw(message"))

    def test_nur_mit_einem_weg_zum_neubau(self):
        self.assertIn("self.format_chosen_by_caller = formats is not None \\"
                      "\n            and rebuild_pain is not None",
                      self.controller)

    def test_jeder_weitere_versuch_auf_eigener_verbindung(self):
        body = self.client.split("def _send_in_a_format_the_bank_takes(")[1]
        body = body.split("\ndef ")[0]
        self.assertIn("sepa_formats.send_in_turn(known, send)", body)
        self.assertIn("if tried:\n            current[0] = FinTSController(",
                      body)
        self.assertIn("_recorded(ctl, kefiya_login,", body)

    def test_ohne_weiteres_format_die_meldung(self):
        body = self.client.split("def _send_in_a_format_the_bank_takes(")[1]
        body = body.split("\ndef ")[0]
        self.assertLess(body.index("_keep_before_the_refusal(known)"),
                        body.index("frappe.throw(str(refusal)"))

    def test_jeder_versuch_wird_mitgeschrieben(self):
        body = self.client.split("def _recorded(")[1].split("\ndef ")[0]
        self.assertIn("log_bank_traffic_on_error(", body)

    def test_die_freigabe_wird_mitgeschrieben(self):
        self.assertIn("self.fints_connection) as traffic:", self.controller)
        self.assertIn("if self.release_outcome != release_outcome.RELEASED:"
                      "\n                        traffic.write(",
                      self.controller)

    def test_ein_rekorder_fuer_alles(self):
        """Fund 3 des Reviews vom 21.12.2026: log_bank_traffic_on_error
        steht auf recording_bank_traffic, statt eigene Haken zu setzen."""
        with open(os.path.join(HIER, "..", "..", "utils",
                               "fints_bank_errors.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        body = source.split("def log_bank_traffic_on_error(")[1].split(
            "\ndef ")[0]
        self.assertIn("with recording_bank_traffic(client) as traffic:", body)
        self.assertNotIn("hooks", body)

    def test_beide_sendewege(self):
        self.assertEqual(
            self.client.count("_send_in_a_format_the_bank_takes("), 3)
        self.assertEqual(self.client.count(
            "lambda ctl, formats, tried: ctl.submit_sepa_transfer("), 2)
        self.assertEqual(self.client.count(
            "                formats=formats,\n"
            "                tried=tried,\n"), 2)


class TestDieGanzeNachrichtAbgelehnt(unittest.TestCase):
    """21.12.2026: 9050/9110 fuer die Nachricht, und kefiya meldete
    "keine Signatur"."""

    def test_9xxx_ist_eine_ablehnung(self):
        from kefiya.utils import fints_response

        verdict = fints_response.refused_in_answer([
            ("3060", "Bitte beachten Sie die Hinweise.", None),
            ("9050", "Die Nachricht enthaelt Fehler.", None),
            ("9110", "Technischer Fehler", "4")])
        self.assertTrue(fints_response.refused(verdict))
        self.assertEqual([line["code"] for line in verdict["lines"]],
                         ["9050", "9110"])

    def test_ohne_9xxx_nichts(self):
        from kefiya.utils import fints_response

        self.assertIsNone(fints_response.refused_in_answer(
            [("0020", "Auftrag ausgefuehrt.", None)]))
        self.assertIsNone(fints_response.refused_in_answer(None))


class TestWasAbgelehntWurde(unittest.TestCase):
    """fints_response.refusal_of: was die Bank ablehnte, in einem Wort."""

    def setUp(self):
        from kefiya.utils import fints_response
        self.fr = fints_response

    def test_das_format_genannt(self):
        kind, _verdict_ = self.fr.refusal_of(_verdict(
            ("9210", "VOP-Auftrag ungueltig."),
            ("9210", "Sepa-Format nicht mehr gültig.")), None)
        self.assertEqual(kind, self.fr.FORMAT_NAMED)

    def test_ein_anderes_nein(self):
        kind, _verdict_ = self.fr.refusal_of(_verdict(
            ("9210", "VOP-Auftrag ungueltig."),
            ("9210", "Gueltigkeit des VOP-Auftrags abgelaufen.")), None)
        self.assertEqual(kind, self.fr.ORDER_REFUSED)

    def test_die_ganze_nachricht_ohne_ausfuehrung(self):
        kind, verdict = self.fr.refusal_of(None, [
            ("9050", "Die Nachricht enthaelt Fehler.", None),
            ("9110", "Technischer Fehler", "4")])
        self.assertEqual(kind, self.fr.WHOLE_MESSAGE)
        self.assertTrue(self.fr.refused(verdict))

    def test_ausgefuehrt_heisst_kein_zweiter_versuch(self):
        kind, _verdict_ = self.fr.refusal_of(None, [
            ("0020", "Auftrag ausgefuehrt.", None),
            ("9050", "Die Nachricht enthaelt Fehler.", None)])
        self.assertEqual(kind, self.fr.ORDER_REFUSED)

    def test_kein_nein(self):
        kind, _verdict_ = self.fr.refusal_of(
            None, [("0020", "Auftrag ausgefuehrt.", None)])
        self.assertEqual(kind, self.fr.NO_REFUSAL)

    def test_something_executed(self):
        self.assertTrue(self.fr.something_executed(
            [("0020", "Auftrag ausgefuehrt.", None)]))
        self.assertTrue(self.fr.something_executed(
            [("0900", "Freigabe erfolgreich", None)]))
        self.assertFalse(self.fr.something_executed(
            [("9050", "Die Nachricht enthaelt Fehler.", None),
             ("9110", "Technischer Fehler", None)]))


if __name__ == "__main__":
    unittest.main()
