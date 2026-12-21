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
        self.assertIn('if following and getattr(self, "format_retry", False):'
                      "\n            raise FormatRefused(message,", body)
        self.assertLess(body.index("raise FormatRefused(message,"),
                        body.index("frappe.throw(message"))

    def test_nur_mit_einem_weg_zum_neubau(self):
        self.assertIn("self.format_retry = bool(format_retry) and"
                      " rebuild_pain is not None", self.controller)

    def test_einmal_und_nicht_oefter(self):
        body = self.client.split("def _submit_fixing_the_format(")[1]
        body = body.split("\ndef ")[0]
        self.assertIn("lambda: submit(controller, True)", body)
        self.assertIn("lambda: submit(second, False, avoid)", body)
        self.assertIn("avoid = {refused.schema}", body)
        self.assertEqual(body.count("submit("), 2)
        self.assertEqual(body.count("except FormatRefused"), 1)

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
        self.assertEqual(self.client.count("_submit_fixing_the_format("), 3)
        self.assertEqual(self.client.count("format_retry=retry,"), 2)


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


class TestAuchBeiAblehnungDerGanzenNachricht(unittest.TestCase):
    """9050/9110 ohne Ausfuehrung: auch dann einmal das naechste Format,
    bei jeder Bank -- aber nicht gemerkt, die Bank hat das Format nicht
    genannt."""

    @classmethod
    def setUpClass(cls):
        with open(CONTROLLER, encoding="utf-8") as handle:
            cls.controller = handle.read()

    def _body(self):
        return self.controller.split("def _refuse_a_refused_order(")[1]\
            .split("\n    def ")[0]

    def test_naechstes_format_ohne_merken(self):
        body = self._body()
        branch = body.split("elif whole_message and not"
                            " fints_response.something_executed(answer):")[1]
        branch = branch.split("frappe.log_error(")[0]
        self.assertIn("sepa_descriptor.next_after(", branch)
        self.assertNotIn("_remember_refused_schema", branch)

    def test_der_hinweis_nur_wenn_gemerkt(self):
        self.assertIn("if following and kept:", self._body())

    def test_nie_dasselbe_format_zweimal(self):
        self.assertIn('| set(getattr(self, "avoid_schemas", None) or ())',
                      self.controller)
        self.assertIn("self.avoid_schemas = set(avoid_schemas or ())",
                      self.controller)

    def test_ausgefuehrt_heisst_kein_zweiter_versuch(self):
        from kefiya.utils import fints_response

        self.assertTrue(fints_response.something_executed(
            [("0020", "Auftrag ausgefuehrt.", None)]))
        self.assertTrue(fints_response.something_executed(
            [("0900", "Freigabe erfolgreich", None)]))
        self.assertFalse(fints_response.something_executed(
            [("9050", "Die Nachricht enthaelt Fehler.", None),
             ("9110", "Technischer Fehler", None)]))


class TestDasFunktionierendeFormatWirdGemerkt(unittest.TestCase):
    """21.12.2026: "merke dir, wenn ein Format nicht geht, aber ein
    anderes"."""

    @classmethod
    def setUpClass(cls):
        with open(CONTROLLER, encoding="utf-8") as handle:
            cls.controller = handle.read()
        with open(os.path.join(HIER, "..", "..", "utils", "client.py"),
                  encoding="utf-8") as handle:
            cls.client = handle.read()

    def test_nach_dem_gelungenen_zweiten_versuch(self):
        body = self.client.split("def _submit_fixing_the_format(")[1]
        body = body.split("\ndef ")[0]
        self.assertLess(body.index("lambda: submit(second, False, avoid)"),
                        body.index("second.remember_working_schema(avoid)"))

    def test_beides_wird_gemerkt(self):
        body = self.controller.split("def remember_working_schema(")[1]
        body = body.split("\n    def ")[0]
        self.assertIn("frappe.db.set_global(self._works_key(kind), schema)",
                      body)
        self.assertIn("set(refused_before or ())", body)

    def test_das_funktionierende_kommt_zuerst(self):
        body = self.controller.split("def _pain_descriptor(")[1]
        body = body.split("\n    def ")[0]
        self.assertLess(body.index("self._working_schema(self.sepa_kind)"),
                        body.index("sepa_descriptor.schema_for("))
        self.assertIn("works not in refused", body)
