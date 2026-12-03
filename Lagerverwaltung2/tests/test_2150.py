"""2.15.0: Argonflaschenbündel bei der Schichtübergabe (wie Stickstoff, Anzahl im Käfig einstellbar). Alle Daten erfunden."""
from __future__ import annotations

import io
import json

from test_2130 import _team_id
from test_2140 import _schicht_mit_meldung
from test_pruefung import anzahl


def test_argon_ein_buendel_pflicht_und_anzeige(env, monkeypatch):
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    einr = robert.get("/ih/schichtbuch/einrichten").text
    assert "Argonflaschenbündel bei der Übergabe" in einr and "Stickstoffbündel bei der Übergabe" in einr
    assert 'id="ar_anz" name="anzahl" type="number" min="1" max="12" value="1"' in einr  # Vorgabe: 1 Bündel im Käfig
    assert 'id="argon"' not in robert.get("/ih/schichtbuch/beenden").text  # aus (Standard)
    # Anzahl prüfen
    for falsch in ("0", "13", "x"):
        assert "Anzahl im Käfig" in robert.post("/ih/schichtbuch/einrichten/argon", data={"aktiv": "on", "anzahl": falsch}, follow_redirects=True).text
    r = robert.post("/ih/schichtbuch/einrichten/argon", data={"aktiv": "on", "anzahl": "1", "einheit": "bar", "mindest": "30"}, follow_redirects=True)
    assert "eingeschaltet (1 im Käfig)" in r.text
    form = robert.get("/ih/schichtbuch/beenden").text
    assert "Argonflaschenbündel – aktueller Stand" in form and 'name="ar_0"' in form and 'name="ar_an"' not in form and "Argonbündel" in form
    assert 'id="stickstoff"' not in form  # Stickstoff bleibt aus
    assert "Argonbündel – Stand [bar] (Pflicht)" in robert.get("/ih/schichtbuch/papier").text
    # Pflicht
    r = robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid}, follow_redirects=True)
    assert "Argonflaschenbündel: bitte den aktuellen Stand eintragen (Argonbündel)" in r.text and anzahl(eng, "SELECT beendet_am FROM sb_schichten") is None
    uhr.stelle(2026, 12, 3, 18, 1)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "ar_0": "160", "ar_bemerkung": "neues Bündel seit heute"})
    d = json.loads(anzahl(eng, "SELECT argon FROM sb_schichten WHERE id=:s", s=sid))
    assert d == {"werte": [{"name": "Argonbündel", "wert": 160.0, "angeschlossen": False}], "einheit": "bar", "bemerkung": "neues Bündel seit heute"}
    assert anzahl(eng, "SELECT stickstoff FROM sb_schichten WHERE id=:s", s=sid) is None
    seite = roberto.get("/ih/schichtbuch").text
    panel = seite.split('id="argon"')[1].split("</section>")[0]
    assert "Argonflaschenbündel" in panel and "160 bar" in panel and "neues Bündel seit heute" in panel
    assert "Ar: Argonbündel 160 bar" in seite  # vorherige Schichten
    # zweite Übergabe: Differenz und Warnung, Verlauf, Excel
    roberto.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Blau"), "schichtfuehrer": "Roberto"})
    nacht = anzahl(eng, "SELECT max(id) FROM sb_schichten")
    uhr.stelle(2026, 12, 4, 6, 1)
    roberto.post("/ih/schichtbuch/beenden", data={"schicht_id": nacht, "ar_0": "25"})
    panel = roberto.get("/ih/schichtbuch").text.split('id="argon"')[1].split("</section>")[0]
    assert "(-135)" in panel and "unter 30" in panel
    v = roberto.get("/ih/schichtbuch/argon").text
    assert "Argonflaschenbündel – Stand bei den Übergaben" in v and v.count("Argonbündel:") == 2
    from openpyxl import load_workbook
    x = roberto.get("/ih/schichtbuch/argon/export.xlsx")
    assert "Argonbuendel_" in x.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(x.content)).active
    assert ws["F1"].value == "Argonbündel" and ws["F2"].value == 25


def test_stickstoff_und_argon_zusammen_und_anzahl_aendern(env, monkeypatch):
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    robert.post("/ih/schichtbuch/einrichten/stickstoff", data={"aktiv": "on", "anzahl": "3"})
    robert.post("/ih/schichtbuch/einrichten/argon", data={"aktiv": "on", "anzahl": "2"})
    form = robert.get("/ih/schichtbuch/beenden").text
    for f in ("n2_0", "n2_1", "n2_2", "ar_0", "ar_1"):
        assert f'name="{f}"' in form
    assert "Stickstoffbündel 3" in form and "Argonbündel 2" in form and 'name="ar_an"' in form
    # Stickstoff vollständig, Argon fehlt -> nicht beendet
    r = robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "100", "n2_1": "100", "n2_2": "100", "ar_0": "150"}, follow_redirects=True)
    assert "Argonflaschenbündel: bitte den aktuellen Stand eintragen (Argonbündel 2)" in r.text and anzahl(eng, "SELECT beendet_am FROM sb_schichten") is None
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "100", "n2_1": "90", "n2_2": "80", "n2_an": "2",
                                                 "ar_0": "150", "ar_1": "20", "ar_an": "0"})
    n2 = json.loads(anzahl(eng, "SELECT stickstoff FROM sb_schichten"))
    ar = json.loads(anzahl(eng, "SELECT argon FROM sb_schichten"))
    assert [w["wert"] for w in n2["werte"]] == [100, 90, 80] and n2["werte"][2]["angeschlossen"]
    assert [(w["name"], w["angeschlossen"]) for w in ar["werte"]] == [("Argonbündel 1", True), ("Argonbündel 2", False)]
    seite = roberto.get("/ih/schichtbuch").text
    assert 'id="stickstoff"' in seite and 'id="argon"' in seite
    # Anzahl wieder auf 1, eigene Bezeichnung
    robert.post("/ih/schichtbuch/einrichten/argon", data={"aktiv": "on", "anzahl": "1", "buendel": "Argon Käfig Halle 2"})
    form = roberto.get("/ih/schichtbuch/beenden?schicht=" + str(sid)).text  # beendet: zeigt Hinweis, kein Formular
    from app.services import sperre_sb as sp
    with eng.connect() as con:
        assert sp.einstellung(con, "ar")["buendel"] == ["Argon Käfig Halle 2"]
    # Argon aus, Stickstoff bleibt an
    robert.post("/ih/schichtbuch/einrichten/argon", data={"anzahl": "1"})
    uhr.stelle(2026, 12, 2, 18, 3)
    roberto.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Blau"), "schichtfuehrer": "Roberto"})
    form = roberto.get("/ih/schichtbuch/beenden").text
    assert 'id="argon"' not in form and 'id="stickstoff"' in form


def test_uebergebene_schicht_laesst_sich_nicht_neu_beginnen(env, monkeypatch):
    """Lücke aus 2.14.0: „Schicht beginnen“ für dieselbe Schichtzeit überschrieb Team und Schichtführer der übergebenen Schicht."""
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid})
    vorher = anzahl(eng, "SELECT team_id || '|' || schichtfuehrer FROM sb_schichten")
    r = roberto.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Blau"), "schichtfuehrer": "Roberto"}, follow_redirects=True)
    assert "schon übergeben und verriegelt" in r.text
    assert anzahl(eng, "SELECT team_id || '|' || schichtfuehrer FROM sb_schichten") == vorher
    # Nachtrag in die übergebene Schicht: Meldung ja, aber Schichtdaten bleiben
    roberto.post("/ih/schichtbuch/neu", data={"titel": "vom Papier", "nachtrag": "on", "zeitpunkt": "2026-12-02T06:02",
                                              "nachtrag_team": str(_team_id(eng, "Rot")), "nachtrag_schichtfuehrer": "Jemand"})
    assert anzahl(eng, "SELECT count(*) FROM sb_meldungen WHERE titel='vom Papier' AND schicht_id=:s", s=sid) == 1
    assert anzahl(eng, "SELECT team_id || '|' || schichtfuehrer FROM sb_schichten WHERE id=:s", s=sid) == vorher


def test_anzahl_aendern_nummeriert_vorgabenamen_neu(env):
    from app.services import sperre_sb as sp
    from test_pruefung import schreib
    cfg, eng = env
    with schreib(eng) as con:
        assert sp.speichern(con, "ar", True, "Argonbündel", "bar", "", "2")["buendel"] == ["Argonbündel 1", "Argonbündel 2"]
        assert sp.speichern(con, "ar", True, "Argonbündel 1\nArgonbündel 2", "bar", "", "1")["buendel"] == ["Argonbündel"]
        assert sp.speichern(con, "ar", True, "Käfig Nord", "bar", "", "2")["buendel"] == ["Käfig Nord", "Argonbündel 1"]
        assert sp.speichern(con, "n2", True, "Stickstoffbündel 1\nStickstoffbündel 2", "bar", "", "3")["buendel"] == [
            "Stickstoffbündel 1", "Stickstoffbündel 2", "Stickstoffbündel 3"]
