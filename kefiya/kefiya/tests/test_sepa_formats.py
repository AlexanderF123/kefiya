# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Das Formatgedaechtnis, ausgefuehrt statt gelesen.

Ein Datensatz je Bank und Auftragsart (sepa_formats.SepaFormats) und die
Sendeschleife (send_in_turn): hoechstens zwei Versuche, der zweite nie in
einem Format, das abgelehnt oder schon versucht war. Gemessen an der
comdirect am 20./21.12.2026: .001.03 -> 9210, .001.09 -> 9050/9110, ihre
Liste nennt nur .003.03.
"""

import json
import unittest

from kefiya.utils import sepa_descriptor as sd
from kefiya.utils import sepa_formats as sf
from kefiya.utils.fints_errors import FormatRefused

BLZ = "99999999"
COMDIRECT_LISTE = ["urn:iso:std:iso:20022:tech:xsd:pain.001.003.03"]
VOLKSBANK_LISTE = ["sepade:xsd:pain.001.001.03_GBIC_3.xsd",
                   "sepade:xsd:pain.001.001.09_GBIC_4.xsd"]


class Store(object):
    """Statt frappe.db.get_global / set_global."""

    def __init__(self, data=None):
        self.data = dict(data or {})
        self.writes = 0

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value
        self.writes += 1


def _record(store=None, kind=sd.KIND_TRANSFER):
    return sf.SepaFormats(BLZ, kind, store if store is not None else Store())


class TestDerDatensatz(unittest.TestCase):

    def test_ohne_vorgeschichte_entscheidet_die_liste(self):
        known = _record()
        self.assertEqual(known.choose(COMDIRECT_LISTE), sd.PAIN_001_003_03)
        self.assertEqual(known.choose(VOLKSBANK_LISTE), sd.PAIN_001_03)

    def test_das_funktionierende_kommt_zuerst(self):
        known = _record(Store({sf.KEY.format(BLZ, sd.KIND_TRANSFER):
                               json.dumps({"refused": [sd.PAIN_001_03],
                                           "works": sd.PAIN_001_09})}))
        self.assertEqual(known.choose(VOLKSBANK_LISTE), sd.PAIN_001_09)

    def test_abgelehnt_kommt_nicht_mehr_in_frage(self):
        known = _record()
        known.refused(sd.PAIN_001_03)
        self.assertEqual(known.choose(VOLKSBANK_LISTE), sd.PAIN_001_09)

    def test_der_zweite_versuch_nie_im_selben_format(self):
        known = _record()
        first = known.choose(COMDIRECT_LISTE)
        second = known.choose(COMDIRECT_LISTE, [first])
        self.assertNotEqual(first, second)
        self.assertIsNotNone(second)

    def test_nichts_bleibt(self):
        known = _record()
        for schema in sd.PREFERENCE:
            known.refused(schema)
        self.assertIsNone(known.choose(COMDIRECT_LISTE, [sd.PAIN_001_03]))

    def test_das_alte_gedaechtnis_wird_gelesen(self):
        store = Store({
            sf.LEGACY_REFUSED.format(BLZ, sd.KIND_TRANSFER): sd.PAIN_001_03,
        })
        known = _record(store)
        self.assertEqual(known.refused_formats, {sd.PAIN_001_03})
        self.assertFalse(known.save())

    def test_geschrieben_wird_nur_was_sich_aendert(self):
        store = Store()
        known = _record(store)
        self.assertFalse(known.save())
        known.refused(sd.PAIN_001_03)
        known.worked(sd.PAIN_001_003_03)
        self.assertTrue(known.save())
        self.assertEqual(store.writes, 1)
        self.assertEqual(
            json.loads(store.data[sf.KEY.format(BLZ, sd.KIND_TRANSFER)]),
            {"refused": [sd.PAIN_001_03], "works": sd.PAIN_001_003_03})
        self.assertFalse(known.save())
        self.assertEqual(store.writes, 1)

    def test_je_auftragsart_ein_datensatz(self):
        store = Store()
        known = _record(store, sd.KIND_SCHEDULED)
        known.refused(sd.PAIN_001_03)
        known.save()
        self.assertEqual(_record(store).choose([]), sd.PAIN_001_03)
        self.assertEqual(_record(store, sd.KIND_SCHEDULED).choose([]),
                         sd.PAIN_001_09)

    def test_ein_spaeter_abgelehntes_funktionierendes(self):
        known = _record()
        known.worked(sd.PAIN_001_09)
        known.refused(sd.PAIN_001_09)
        self.assertIsNone(known.works)


class Bank(object):
    """Antwortet je Format: True nimmt, "named"/"whole" lehnt ab."""

    def __init__(self, answers, listed):
        self.answers = answers
        self.listed = listed
        self.sent = []

    def send_with(self, known):
        def send(tried):
            schema = known.choose(self.listed, tried)
            self.sent.append(schema)
            answer = self.answers.get(schema, True)
            if answer is True:
                return {"status": "submitted"}, schema
            raise FormatRefused("refused", named=answer == "named",
                                schema=schema, listed=self.listed)
        return send


class TestDieSendeschleife(unittest.TestCase):

    def test_die_comdirect_vom_21_12(self):
        """.001.03 war gemerkt als abgelehnt; .003.03 nach der Liste."""
        known = _record()
        bank = Bank({sd.PAIN_001_03: "named", sd.PAIN_001_09: "whole"},
                    COMDIRECT_LISTE)
        result = sf.send_in_turn(known, bank.send_with(known))
        self.assertEqual(result, {"status": "submitted"})
        self.assertEqual(bank.sent, [sd.PAIN_001_003_03])

    def test_zweiter_versuch_und_beides_gemerkt(self):
        known = _record()
        bank = Bank({sd.PAIN_001_03: "whole"}, VOLKSBANK_LISTE)
        sf.send_in_turn(known, bank.send_with(known))
        self.assertEqual(bank.sent, [sd.PAIN_001_03, sd.PAIN_001_09])
        self.assertEqual(known.refused_formats, {sd.PAIN_001_03})
        self.assertEqual(known.works, sd.PAIN_001_09)
        self.assertTrue(known.changed)

    def test_hoechstens_zweimal(self):
        known = _record()
        bank = Bank({schema: "named" for schema in sd.PREFERENCE}, [])
        with self.assertRaises(FormatRefused):
            sf.send_in_turn(known, bank.send_with(known))
        self.assertEqual(len(bank.sent), 2)
        self.assertEqual(len(set(bank.sent)), 2)
        # Beide genannt, beide gemerkt -- vor der Meldung.
        self.assertEqual(known.refused_formats, set(bank.sent))
        self.assertIsNone(known.works)

    def test_ganze_nachricht_wird_nicht_als_format_gemerkt(self):
        known = _record()
        bank = Bank({schema: "whole" for schema in sd.PREFERENCE}, [])
        with self.assertRaises(FormatRefused):
            sf.send_in_turn(known, bank.send_with(known))
        self.assertEqual(known.refused_formats, set())

    def test_ohne_weiteres_format_kein_zweiter_versuch(self):
        known = _record()
        for schema in sd.PREFERENCE:
            if schema != sd.PAIN_001_09:
                known.refused(schema)
        bank = Bank({sd.PAIN_001_09: "named"}, [])
        with self.assertRaises(FormatRefused):
            sf.send_in_turn(known, bank.send_with(known))
        self.assertEqual(bank.sent, [sd.PAIN_001_09])

    def test_beim_ersten_mal_genommen_nichts_geaendert(self):
        store = Store()
        known = _record(store)
        bank = Bank({}, VOLKSBANK_LISTE)
        sf.send_in_turn(known, bank.send_with(known))
        self.assertFalse(known.save())
        self.assertEqual(store.writes, 0)

    def test_eine_andere_ausnahme_geht_durch(self):
        known = _record()

        def send(tried):
            raise RuntimeError("Verbindung weg")

        with self.assertRaises(RuntimeError):
            sf.send_in_turn(known, send)
        self.assertFalse(known.changed)


if __name__ == "__main__":
    unittest.main()
