# -*- coding: utf-8 -*-
# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

"""Die zwei Ausnahmen der FinTS-Strecke, an einer Stelle, die beide sehen.

Sie standen in fints_controller.py. Seit die TAN-Strecke in
fints_tan_session.py wohnt, brauchen beide Module sie -- und der Controller
importiert die TAN-Strecke, also kann die TAN-Strecke nicht den Controller
importieren. Ein Modul ohne eigene Importe loest das, und zwar so, dass es
auch beim naechsten Herausziehen noch traegt.

Der Controller reicht beide Namen weiter, damit
``from kefiya.utils.fints_controller import TanInteractionRequired``
weiter gilt -- client.py tut das an drei Stellen.
"""


class InitFailedException(Exception):
    """Der Zugang kam nicht zustande, oder ein Auftrag kam nicht durch."""


class TanInteractionRequired(InitFailedException):
    """Es liegt an einer TAN: jemand muss etwas freigeben.

    Absichtlich eine Unterart von InitFailedException: Aufrufer, die nur
    wissen wollen, dass es nicht geklappt hat, fangen weiter das Oberste;
    wer die Freigabe abwarten will, fangt dieses hier zuerst.
    """


class BookingsNotOffered(Exception):
    """Die Bank fuehrt fuer dieses Konto nur den Saldo, keine Umsaetze.

    Ihre Kontenliste (HIUPD) nennt fuer das Konto HKSAL, aber weder HKKAZ
    noch HKCAZ. Gefragt hat kefiya trotzdem, und die Sparkasse antwortete
    am 20.12.2026 fuer ein Darlehen und zwei Avale mit "9370 Es liegt keine
    Auftragsberechtigung im Institut vor" -- der ganze Abruf galt als
    gescheitert, auch der Saldo, den die Bank herausgegeben haette. Kein
    Fehler: der Abruf faehrt ohne Umsaetze fort.
    """


class FormatRefused(Exception):
    """Die Bank hat das SEPA-Format abgelehnt, bevor etwas ausgefuehrt war.

    "9210 Sepa-Format nicht mehr gueltig": die Datei wurde nicht einmal
    gelesen, ausgefuehrt ist nichts. Ein Format, das die Bank noch nicht
    abgelehnt hat, ist bekannt. Statt den Nutzer erneut senden zu lassen,
    sendet der Aufrufer im selben Vorgang einmal im naechsten Format -- so
    gewollt am 21.12.2026: "wenn ein Uebertragungsfehler auftritt, der
    behebbar ist, behebe ihn immer gleich". Der Text ist die Meldung, die
    sonst gezeigt worden waere; ``named``, ob die Bank das Format selbst
    genannt hat ("Sepa-Format nicht mehr gueltig") -- nur dann wird es als
    abgelehnt gemerkt. ``schema``: das gesendete Format, ``listed``: was die
    Bank fuer diese Auftragsart nennt -- damit der Aufrufer weiss, ob noch
    eines bleibt.
    """

    def __init__(self, message, named=False, schema=None, listed=()):
        super().__init__(message)
        self.named = bool(named)
        self.schema = schema
        self.listed = list(listed or ())
