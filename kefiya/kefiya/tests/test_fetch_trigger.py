# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Ein Import sagt, wer ihn ausgeloest hat: der Zeitplan oder eine Person.

Am 27.11.2026 lieferte der naechtliche Abruf bis Mittag keinen einzigen
Import, und niemand wurde benachrichtigt. Der Waechter, der seitdem um 09:00
fragt "hat die Nacht geliefert?", konnte den Abruf der Nacht von einem Abruf
von Hand nur am Ersteller unterscheiden (Administrator). Das traegt, solange
niemand als Administrator von Hand abruft -- ein Vertrag, den keiner
geschrieben hat. Jetzt steht es am Import selbst.

Festgehalten wird:

  * Das Feld gibt es, es ist schreibgeschuetzt, wird beim Kopieren nicht
    mitgenommen und steht ohne Angabe auf "Manual". Damit ist jeder Weg, der
    nichts davon weiss (Knopf am Zugang, Sammelabruf, Demodaten), ein Abruf
    von Hand -- im Zweifel also KEIN Lebenszeichen der Nacht.
  * Nur der Zeitplan schreibt "Scheduled", und auch er nur, wenn er nicht von
    Hand gestartet wurde ("jetzt ausfuehren" ist eine Person).
"""

import json
import os
import unittest

HIER = os.path.dirname(os.path.abspath(__file__))
DOCTYPE = os.path.join(os.path.dirname(HIER), "doctype")


def _import_fields():
    path = os.path.join(DOCTYPE, "kefiya_import", "kefiya_import.json")
    with open(path, encoding="utf-8") as handle:
        return {f["fieldname"]: f for f in json.load(handle)["fields"]}


def _schedule_source():
    path = os.path.join(DOCTYPE, "kefiya_schedule", "kefiya_schedule.py")
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class TestFetchTriggerField(unittest.TestCase):

    def test_das_feld_gibt_es_mit_zwei_werten(self):
        field = _import_fields().get("fetch_trigger")
        self.assertIsNotNone(field, "Kefiya Import hat kein Feld fetch_trigger")
        self.assertEqual(field["fieldtype"], "Select")
        self.assertEqual(field["options"].split("\n"), ["Manual", "Scheduled"])

    def test_ohne_angabe_ist_es_von_hand(self):
        self.assertEqual(_import_fields()["fetch_trigger"].get("default"), "Manual")

    def test_niemand_aendert_es_hinterher(self):
        field = _import_fields()["fetch_trigger"]
        self.assertEqual(field.get("read_only"), 1)
        self.assertEqual(field.get("no_copy"), 1)


class TestNurDerZeitplanSchreibtScheduled(unittest.TestCase):

    def test_der_zeitplan_setzt_es_beim_anlegen(self):
        source = _schedule_source()
        self.assertIn("'fetch_trigger': 'Manual' if manual else 'Scheduled'", source)

    def test_es_steht_im_selben_dokument_wie_der_login(self):
        # Gesetzt beim Anlegen, nicht nachgetragen: ein nachtraeglicher
        # set_value liefe nach save() und fehlte, wenn der Abruf scheitert.
        source = _schedule_source()
        anlage = source.index("'doctype': 'Kefiya Import',")
        ende = source.index("})", anlage)
        self.assertIn("'fetch_trigger'", source[anlage:ende])

    def test_kein_anderer_weg_behauptet_den_zeitplan(self):
        wurzel = os.path.dirname(os.path.dirname(HIER))
        treffer = []
        for ordner, _dirs, dateien in os.walk(wurzel):
            for datei in dateien:
                if not datei.endswith(".py") or datei == os.path.basename(__file__):
                    continue
                pfad = os.path.join(ordner, datei)
                with open(pfad, encoding="utf-8") as handle:
                    text = handle.read()
                if "'Scheduled'" in text and "fetch_trigger" in text:
                    treffer.append(os.path.relpath(pfad, wurzel))
        self.assertEqual(
            treffer, [os.path.join("kefiya", "doctype", "kefiya_schedule",
                                   "kefiya_schedule.py")])


if __name__ == "__main__":
    unittest.main()
