# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Welchen Namen das SEPA-Schema im Auftrag traegt -- den der Bank.

Ohne frappe und ohne Bank, wie fints_response und pain_iban_only: das hier
entscheidet, was in einem Zahlungsauftrag steht.

Ein HKCCS traegt neben der pain.001 einen "SEPA Descriptor": den Namen des
Schemas, nach dem die Datei gebaut ist. Die Bank nennt in HISPAS, welche
Namen sie kennt, und der Auftrag muss einen davon tragen. python-fints
schickt, wenn niemand etwas anderes sagt, immer denselben::

    urn:iso:std:iso:20022:tech:xsd:pain.001.001.03

Die Sparkasse kennt genau diesen. Die Volksbank kennt ihn nicht -- sie
schreibt ihre Liste anders::

    sepade:xsd:pain.001.001.03.xsd
    sepade:xsd:pain.001.001.03_GBIC_2.xsd
    sepade:xsd:pain.001.001.03_GBIC_3.xsd
    sepade:xsd:pain.001.001.09.xsd
    ...

Jeder Auftrag an die Volksbank ging also mit einem Schemanamen hinaus, den
die Bank nicht fuehrt. Sie nahm ihn an, begann die Empfaengerpruefung --
und brach bei der zweiten Nachfrage mit "9000 Weitere Verarbeitung des
Auftrags aufgrund interner Probleme fehlgeschlagen" ab. Sechsmal, mit
Echtzeit und ohne, an drei Empfaenger. Hibiscus, das bei Volksbanken
ueberweist, nimmt den Namen aus der Liste der Bank.
"""

#: Was python-fints ohne Angabe schickt.
DEFAULT_PAIN_001 = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"

#: Die beiden Schemata, nach denen kefiya eine Ueberweisung baut.
PAIN_001_03 = "pain.001.001.03"
PAIN_001_09 = "pain.001.001.09"

#: Der ISO-Name von pain.001.001.09, fuer eine Bank, die ihn selbst fuehrt
#: oder keinen eigenen nennt.
URN_PAIN_001_09 = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"

#: Die deutsche (DK-)Auspraegung von pain.001.001.03: derselbe Aufbau, ein
#: anderer Namensraum. Die comdirect nennt fuer Ueberweisungen nur diese
#: (HISPAS, 20.12.2026) und lehnte .001.03 mit "9210 Sepa-Format nicht mehr
#: gueltig", .001.09 mit "9050 / 9110 Technischer Fehler" ab (21.12.2026).
#: Ein anderes FinTS-Programm hat eine Ueberweisung an die comdirect in
#: genau dieser Form erfolgreich ausgefuehrt (November 2026).
PAIN_001_003_03 = "pain.001.003.03"
URN_PAIN_001_003_03 = "urn:iso:std:iso:20022:tech:xsd:pain.001.003.03"

#: In dieser Reihenfolge, wenn die Bank mehrere nennt -- die Reihenfolge,
#: die bisher galt, und die DK-Auspraegung erst, wo die Bank sonst nichts
#: nennt.
PREFERENCE = (PAIN_001_03, PAIN_001_09, PAIN_001_003_03)

#: Was gebaut wird, wenn die Bank gar nichts nennt, das kefiya bauen kann.
FALLBACK = (PAIN_001_03, PAIN_001_09)


#: Auftragsarten, fuer die eine Bank ein Schema getrennt fuehren kann. Die
#: comdirect nahm pain.001.001.03 fuer die normale Ueberweisung noch an
#: (15.--18.12.2026), fuer die Echtzeitueberweisung (30.10.2026) und die
#: terminierte (20.12.2026) nicht mehr.
KIND_TRANSFER = "transfer"
KIND_SCHEDULED = "scheduled"
KIND_INSTANT = "instant"


def order_kind(instant_payment=False, scheduled=False):
    """Die Auftragsart, unter der eine Ablehnung des Schemas gemerkt wird."""
    if instant_payment:
        return KIND_INSTANT
    if scheduled:
        return KIND_SCHEDULED
    return KIND_TRANSFER


def format_refused(verdict):
    """Hat die Bank das SEPA-Schema selbst abgelehnt?

    Woertlich, wie die comdirect es sagt (20.12.2026)::

        9210 Sepa-Format nicht mehr gültig. Bitte Software-Anbieter
             kontaktieren.

    Nur 9210 zusammen mit "Sepa-Format" und "nicht mehr": ein 9210 sagt
    sonst nur "Auftrag ungueltig", aus welchem Grund auch immer, und daraus
    folgt kein anderes Schema.
    """
    for line in (verdict or {}).get("lines", []) or []:
        if str(line.get("code") or "") != "9210":
            continue
        text = " ".join(str(line.get(k) or "") for k in ("text", "detail"))
        text = text.lower()
        if "sepa-format" in text and "nicht mehr" in text:
            return True
    return False


def schema_for(supported, refused=()):
    """Nach welchem Schema der Auftrag gebaut wird.

    pain.001.001.03, solange die Bank es fuehrt -- daran haengen Volksbank
    und Sparkasse, und dort laeuft es. pain.001.001.09 nur, wo die Bank .03
    nicht mehr nennt und .09 schon. Gemessen am 30.10.2026 an einem
    comdirect-Konto: eine Echtzeitueberweisung als .03 kam zurueck mit::

        9210 VOP-Auftrag ungueltig.
        9210 Sepa-Format nicht mehr gueltig. Bitte Software-Anbieter
             kontaktieren.

    Eine leere oder unlesbare Liste aendert nichts: dann ist nicht bekannt,
    was die Bank will, und es bleibt beim bisherigen Schema -- die Bank sagt
    es dann selbst.

    Nennt die Bank keines der beiden, aber die deutsche Auspraegung
    pain.001.003.03, dann diese -- so die comdirect: .001.03 lehnte sie mit
    9210 ab, .001.09 mit "9110 Technischer Fehler" (21.12.2026).

    Was die Bank fuer diese Auftragsart schon einmal abgelehnt hat
    (``refused``), kommt nicht mehr in Frage, auch wenn ihre Liste es nennt.
    Bleibt aus der Liste nichts, dann .001.03, sonst .001.09.

    :param supported: was die Bank in HISPAS (oder HIIPZS) nennt
    :param refused: die Schemata, die die Bank fuer diese Auftragsart
        abgelehnt hat
    :return: eines aus PREFERENCE
    """
    refused = set(refused or ())
    names = [str(s) for s in (supported or ()) if s]
    for schema in PREFERENCE:
        if schema not in refused and any(schema in name for name in names):
            return schema
    for schema in FALLBACK:
        if schema not in refused:
            return schema
    return PAIN_001_03


def default_for(schema):
    """Der ISO-Name eines Schemas, wenn die Bank keinen eigenen nennt."""
    if schema == PAIN_001_09:
        return URN_PAIN_001_09
    if schema == PAIN_001_003_03:
        return URN_PAIN_001_003_03
    return DEFAULT_PAIN_001


def next_after(refused, supported=()):
    """Das Schema fuer den naechsten Versuch, oder None, wenn keines bleibt.

    Fuer den zweiten Versuch im selben Senden: nur ein Schema, das noch
    nicht abgelehnt wurde.
    """
    refused = set(refused or ())
    schema = schema_for(supported, refused)
    return None if schema in refused else schema


def as_dk(xml):
    """Eine pain.001.001.03 als pain.001.003.03: nur der Namensraum.

    Der Aufbau ist derselbe; sepaxml baut die DK-Auspraegung nicht selbst.
    """
    if not xml:
        return xml
    return xml.replace(DEFAULT_PAIN_001, URN_PAIN_001_003_03)


def choose(supported, schema="pain.001.001.03", default=DEFAULT_PAIN_001):
    """Der Name, unter dem diese Bank das Schema fuehrt.

    Genau die Eintraege der Bank, die das Schema nennen, kommen in Frage.
    Traegt die Bank die ISO-URN selbst, ist es die. Sonst der hoechste der
    uebrigen -- bei der Volksbank ist das ``..._GBIC_3.xsd``, die juengste
    DK-Auspraegung desselben Schemas, so wie es Hibiscus haelt. Nennt die
    Bank das Schema gar nicht, bleibt es beim Vorgabewert: dann ist die
    Liste das Problem, nicht der Name, und die Bank sagt es selbst.

    :param supported: was die Bank in HISPAS (oder HIIPZS) nennt
    :param schema: das Schema, nach dem die Datei gebaut ist
    :return: der Descriptor fuer den Auftrag
    """
    names = [str(s).strip() for s in (supported or ()) if s]
    fits = [name for name in names if schema in name]
    if not fits:
        return default
    if default in fits:
        return default
    return max(fits)


def formats_in(segment):
    """Die Schemanamen aus einem Parametersegment, wie auch immer python-fints
    es geparst hat.

    HISPAS kennt die Bibliothek und legt die Liste unter
    ``parameter.supported_sepa_formats`` ab -- als ``fints.types.ValueList``,
    was **keine** ``list`` ist. Ein ``isinstance(value, (list, tuple))``
    ging daran vorbei, und die Volksbank bekam ihren eigenen Namen deshalb
    nur bei der Echtzeitueberweisung: deren HIIPZS kennt die Bibliothek
    nicht und laesst die Daten als echte Listen liegen. Also wird hier
    jedes Iterable durchlaufen, das keine Zeichenkette ist.

    Beides wird zu einer flachen Liste von Zeichenketten, die "pain."
    enthalten. Nie eine Ausnahme: ein Segment, das sich nicht lesen laesst,
    nennt keine Formate.
    """
    if segment is None:
        return []
    found = []

    def walk(value, tiefe=0):
        if isinstance(value, str):
            if "pain." in value:
                found.append(value)
            return
        if tiefe > 4 or isinstance(value, (bytes, bytearray)):
            return
        try:
            items = list(value)
        except TypeError:
            return
        for item in items:
            walk(item, tiefe + 1)

    try:
        parameter = getattr(segment, "parameter", None)
        walk(getattr(parameter, "supported_sepa_formats", None))
        walk(getattr(segment, "_additional_data", None))
    except Exception:
        return found
    return found
