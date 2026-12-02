"""2.14.0: Schichtbuch – Verriegelung nach der Übergabe (Änderung nur mit Passwort des Anlegenden) und Stand der
Stickstoffbündel als Pflichtfeld bei der Übergabe (ein-/ausschaltbar). Alle Daten erfunden."""
from __future__ import annotations

import io
import json

from sqlalchemy import text, update

from test_2130 import _grund, _team_id
from test_pruefung import anzahl, client, schreib
from test_schichtbuch_280 import _Uhr, _als

PW = "Lager-Test-2026"


def _schicht_mit_meldung(cfg, eng, monkeypatch):
    _grund(cfg, eng)
    uhr = _Uhr(monkeypatch)
    robert, roberto = _als(cfg, "robert"), _als(cfg, "roberto")
    uhr.stelle(2026, 12, 2, 6, 5)
    robert.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Grün"), "schichtfuehrer": "Robert"})
    robert.post("/ih/schichtbuch/neu", data={"titel": "Pumpe P-1 undicht", "beschreibung": "Tropft am Gleitring"})
    mid = anzahl(eng, "SELECT id FROM sb_meldungen")
    sid = anzahl(eng, "SELECT id FROM sb_schichten")
    return uhr, robert, roberto, mid, sid


def test_meldung_nach_uebergabe_verriegelt(env, monkeypatch):
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    # vor der Übergabe: normal änderbar
    roberto.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten", data={"titel": "Pumpe P-1 undicht (Gleitring)", "beschreibung": "Tropft"})
    assert anzahl(eng, "SELECT titel FROM sb_meldungen") == "Pumpe P-1 undicht (Gleitring)"
    uhr.stelle(2026, 12, 2, 18, 2)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "notiz": "ruhig"})
    seite = roberto.get(f"/ih/schichtbuch/meldung/{mid}").text
    assert "verriegelt seit Übergabe" in seite and "Ändern (Passwort nötig)" in seite
    form = roberto.get(f"/ih/schichtbuch/meldung/{mid}/bearbeiten").text
    assert "Passwort von robert" in form and 'name="passwort_anleger"' in form
    neu = {"titel": "Geändert", "beschreibung": "anders"}
    # ohne Passwort, mit fremdem Passwort, ohne Grund: nichts geändert
    assert "Grund" in roberto.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten", data={**neu, "passwort_anleger": PW}).text
    assert "Passwort von robert ist falsch" in roberto.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten",
                                                            data={**neu, "grund": "Tippfehler", "passwort_anleger": "Roberto-falsch"}).text
    assert "ist falsch" in robert.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten", data={**neu, "grund": "x"}).text
    assert anzahl(eng, "SELECT titel FROM sb_meldungen") == "Pumpe P-1 undicht (Gleitring)"
    # mit dem Passwort des Anlegenden und Grund: geändert und festgehalten
    r = roberto.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten", data={**neu, "grund": "Tippfehler", "passwort_anleger": PW})
    assert r.status_code == 303 and anzahl(eng, "SELECT titel FROM sb_meldungen") == "Geändert"
    v = anzahl(eng, "SELECT text FROM sb_verlauf WHERE art='geaendert' AND text LIKE 'Nach der Übergabe%'")
    assert "freigegeben mit dem Passwort von robert" in v and "Grund: Tippfehler" in v
    with eng.connect() as con:
        a = con.execute(text("SELECT benutzer, details FROM audit WHERE aktion='Schichtbuch: gesperrte Meldung geändert'")).mappings().first()
    assert a["benutzer"] == "roberto" and json.loads(a["details"])["freigegeben_von"] == "robert"
    # Ergänzen und Status bleiben ohne Passwort möglich (wird angehängt, nicht überschrieben)
    roberto.post(f"/ih/schichtbuch/meldung/{mid}/ergaenzen", data={"text": "Gleitring getauscht", "status": "erledigt"})
    assert anzahl(eng, "SELECT status FROM sb_meldungen") == "erledigt"
    # Anlegender nicht mehr aktiv: Sperre lässt sich nicht aufheben
    from app.db import users
    with schreib(eng) as con:
        con.execute(update(users).where(users.c.username == "robert").values(aktiv=False))
    assert "nicht mehr aktiv" in roberto.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten", data={**neu, "titel": "X", "grund": "y", "passwort_anleger": PW}).text


def test_wieder_oeffnen_nur_mit_passwort_des_uebergebenden(env, monkeypatch):
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    uhr.stelle(2026, 12, 2, 17, 50)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid})
    seite = roberto.get("/ih/schichtbuch").text
    assert "Passwort von robert" in seite
    roberto.post("/ih/schichtbuch/wieder-oeffnen", data={"schicht_id": sid, "passwort": "falsch"})
    assert anzahl(eng, "SELECT beendet_am IS NOT NULL FROM sb_schichten") == 1
    roberto.post("/ih/schichtbuch/wieder-oeffnen", data={"schicht_id": sid, "passwort": PW})
    assert anzahl(eng, "SELECT beendet_am IS NULL FROM sb_schichten") == 1
    with eng.connect() as con:
        d = json.loads(con.execute(text("SELECT details FROM audit WHERE aktion='Schicht wieder geöffnet'")).scalar())
    assert d["freigegeben_von"] == "robert"
    # wieder offen: Meldungen der Schicht sind wieder normal änderbar
    roberto.post(f"/ih/schichtbuch/meldung/{mid}/bearbeiten", data={"titel": "frei änderbar"})
    assert anzahl(eng, "SELECT titel FROM sb_meldungen") == "frei änderbar"


def test_stickstoff_pflicht_bei_uebergabe_und_abschaltbar(env, monkeypatch):
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    op = _als(cfg, "op")
    # ausgeschaltet (Standard): keine Abfrage
    assert 'id="stickstoff"' not in robert.get("/ih/schichtbuch/beenden").text
    # einschalten nur mit Einrichte-Recht
    assert op.post("/ih/schichtbuch/einrichten/stickstoff", data={"aktiv": "on"}).status_code == 403
    assert "mindestens ein" in robert.post("/ih/schichtbuch/einrichten/stickstoff", data={"aktiv": "on", "buendel": " "}, follow_redirects=True).text
    robert.post("/ih/schichtbuch/einrichten/stickstoff", data={"aktiv": "on", "buendel": "Bündel A\nBündel B\n", "einheit": "bar", "mindest": "50"})
    form = robert.get("/ih/schichtbuch/beenden").text
    assert "Stickstoffbündel – aktueller Stand" in form and 'name="n2_0"' in form and 'name="n2_1"' in form and "Bündel B" in form
    assert "Bündel A – Stand [bar] (Pflicht)" in robert.get("/ih/schichtbuch/papier").text
    # Pflicht: ohne Werte nicht beendet
    r = robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "180"}, follow_redirects=True)
    assert "bitte den aktuellen Stand eintragen (Bündel B)" in r.text and anzahl(eng, "SELECT beendet_am FROM sb_schichten") is None
    assert "Bündel B" in robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "180", "n2_1": "abc"}, follow_redirects=True).text
    uhr.stelle(2026, 12, 2, 18, 1)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "180", "n2_1": "95,5", "n2_an": "0", "n2_bemerkung": "B bald tauschen"})
    d = json.loads(anzahl(eng, "SELECT stickstoff FROM sb_schichten WHERE id=:s", s=sid))
    assert d["werte"] == [{"name": "Bündel A", "wert": 180.0, "angeschlossen": True}, {"name": "Bündel B", "wert": 95.5, "angeschlossen": False}]
    assert d["bemerkung"] == "B bald tauschen" and d["einheit"] == "bar"
    # nächste Schicht sieht den Stand
    seite = roberto.get("/ih/schichtbuch").text.split('id="stickstoff"')[1].split("</section>")[0]
    assert "Bündel A" in seite and "180 bar" in seite and "angeschlossen" in seite and "95,5 bar" in seite and "B bald tauschen" in seite
    # zweite Übergabe: Änderung zur vorherigen, Warnung unter Mindeststand
    roberto.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Blau"), "schichtfuehrer": "Roberto"})
    nacht = anzahl(eng, "SELECT max(id) FROM sb_schichten")
    form = roberto.get("/ih/schichtbuch/beenden").text
    assert 'placeholder="180"' in form and "bei der letzten Übergabe: 95,5 bar" in form
    uhr.stelle(2026, 12, 3, 6, 1)
    roberto.post("/ih/schichtbuch/beenden", data={"schicht_id": nacht, "n2_0": "120", "n2_1": "40", "n2_an": "1"})
    seite = roberto.get("/ih/schichtbuch").text.split('id="stickstoff"')[1].split("</section>")[0]
    assert "(-60)" in seite and "unter 50" in seite
    verlauf = roberto.get("/ih/schichtbuch/stickstoff").text
    assert verlauf.count("Bündel A:") == 2 and "(-55,5)" in verlauf
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(roberto.get("/ih/schichtbuch/stickstoff/export.xlsx").content)).active
    assert [c.value for c in ws[1]][5:7] == ["Bündel A", "Bündel B"] and ws["F2"].value == 120 and ws["H2"].value == "Bündel B"
    # ausschalten: wieder ganz normal ohne Angabe übergeben
    robert.post("/ih/schichtbuch/einrichten/stickstoff", data={"buendel": "Bündel A\nBündel B"})
    roberto.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Gelb"), "schichtfuehrer": "Roberto"})
    tag = anzahl(eng, "SELECT max(id) FROM sb_schichten")
    assert 'id="stickstoff"' not in roberto.get("/ih/schichtbuch/beenden").text
    uhr.stelle(2026, 12, 3, 18, 1)
    roberto.post("/ih/schichtbuch/beenden", data={"schicht_id": tag})
    assert anzahl(eng, "SELECT beendet_am IS NOT NULL FROM sb_schichten WHERE id=:t", t=tag) == 1
    assert 'id="stickstoff"' not in roberto.get("/ih/schichtbuch").text
    assert "Bündel A – Stand" not in roberto.get("/ih/schichtbuch/papier").text
