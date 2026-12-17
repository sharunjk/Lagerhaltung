"""2.16.0: Stand der Gasbündel (Stickstoff, Argon) auch während der Schicht eintragen. Alle Daten erfunden."""
from __future__ import annotations

import io
import json

from test_2130 import _team_id
from test_2140 import _schicht_mit_meldung
from test_pruefung import anzahl
from test_schichtbuch_280 import _als


def test_zwischenstand_waehrend_der_schicht(env, monkeypatch):
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    # ausgeschaltet: kein Formular, Eintrag abgelehnt
    assert "/ih/schichtbuch/gasstand/argon" not in robert.get("/ih/schichtbuch").text
    r = robert.post("/ih/schichtbuch/gasstand/argon", data={"ar_0": "100"}, follow_redirects=True)
    assert "ausgeschaltet" in r.text and anzahl(eng, "SELECT count(*) FROM sb_gasstaende") == 0
    robert.post("/ih/schichtbuch/einrichten/stickstoff", data={"aktiv": "on", "anzahl": "2"})
    robert.post("/ih/schichtbuch/einrichten/argon", data={"aktiv": "on", "anzahl": "1"})
    seite = robert.get("/ih/schichtbuch").text
    assert 'action="/ih/schichtbuch/gasstand/stickstoff"' in seite and 'action="/ih/schichtbuch/gasstand/argon"' in seite
    # Rechte: „Nur lesen“ darf nicht eintragen
    le = _als(cfg, "le")
    assert le.post("/ih/schichtbuch/gasstand/argon", data={"ar_0": "1"}).status_code == 403
    assert "gasstand" not in le.get("/ih/schichtbuch").text
    # unvollständig abgelehnt
    r = robert.post("/ih/schichtbuch/gasstand/stickstoff", data={"n2_0": "180"}, follow_redirects=True)
    assert "bitte den aktuellen Stand eintragen (Stickstoffbündel 2)" in r.text and anzahl(eng, "SELECT count(*) FROM sb_gasstaende") == 0
    # 09:00 Argon, 10:00 Stickstoff – gehören zur laufenden Schicht
    uhr.stelle(2026, 12, 2, 9, 0)
    r = robert.post("/ih/schichtbuch/gasstand/argon", data={"ar_0": "150", "ar_bemerkung": "Rundgang"}, follow_redirects=True)
    assert "Stand eingetragen (Argonbündel: 150 bar)" in r.text
    uhr.stelle(2026, 12, 2, 10, 0)
    roberto.post("/ih/schichtbuch/gasstand/stickstoff", data={"n2_0": "180", "n2_1": "60", "n2_an": "1"})
    with eng.connect() as con:
        from sqlalchemy import text
        rows = con.execute(text("SELECT gas, schicht_id, benutzer, daten FROM sb_gasstaende ORDER BY id")).mappings().all()
    assert [(r["gas"], r["schicht_id"], r["benutzer"]) for r in rows] == [("ar", sid, "robert"), ("n2", sid, "roberto")]
    assert json.loads(rows[1]["daten"])["werte"][1] == {"name": "Stickstoffbündel 2", "wert": 60.0, "angeschlossen": True}
    # Anzeige im Schichtbuch: Zwischenstand mit Name und Zeit
    panel = robert.get("/ih/schichtbuch").text.split('id="argon"')[1].split("</section>")[0]
    assert "Zwischenstand 02.12.2026 09:00 · robert" in panel and "150 bar" in panel and "Rundgang" in panel
    # zweiter Zwischenstand: Änderung zum vorherigen
    uhr.stelle(2026, 12, 2, 14, 0)
    robert.post("/ih/schichtbuch/gasstand/argon", data={"ar_0": "120"})
    panel = robert.get("/ih/schichtbuch").text.split('id="argon"')[1].split("</section>")[0]
    assert "120 bar" in panel and "(-30)" in panel
    # Übergabe: Pflicht bleibt, vorbelegt mit dem letzten Zwischenstand dieser Schicht
    form = robert.get("/ih/schichtbuch/beenden").text
    assert "Vorbelegt mit dem Zwischenstand von 14:00 Uhr" in form and 'name="ar_0" required' in form and 'value="120"' in form
    assert 'value="180"' in form and 'value="60"' in form
    assert "Argonflaschenbündel: bitte den aktuellen Stand" in robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "180", "n2_1": "60"},
                                                                           follow_redirects=True).text
    uhr.stelle(2026, 12, 2, 18, 1)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "n2_0": "175", "n2_1": "55", "n2_an": "1", "ar_0": "115"})
    assert json.loads(anzahl(eng, "SELECT argon FROM sb_schichten WHERE id=:s", s=sid))["werte"][0]["wert"] == 115
    # Verlauf: Übergabe und Zwischenstände, neueste zuerst, mit Art
    v = robert.get("/ih/schichtbuch/argon").text
    assert v.count("Argonbündel:") == 3 and v.index("115 bar") < v.index("120 bar") < v.index("150 bar")
    assert v.count(">während der Schicht</span>") == 2 and v.count(">Übergabe</span>") == 1 and "(-5)" in v
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(robert.get("/ih/schichtbuch/argon/export.xlsx").content)).active
    assert [ws.cell(i, 6).value for i in (2, 3, 4)] == [115, 120, 150]
    assert [ws.cell(i, 10).value for i in (2, 3, 4)] == ["Übergabe", "während der Schicht", "während der Schicht"]
    # nach der Übergabe: Zwischenstand ohne laufende Schicht wird ohne Schicht gespeichert (nichts wird angelegt)
    n = anzahl(eng, "SELECT count(*) FROM sb_schichten")
    uhr.stelle(2026, 12, 2, 18, 20)
    robert.post("/ih/schichtbuch/gasstand/argon", data={"ar_0": "114"})
    assert anzahl(eng, "SELECT count(*) FROM sb_schichten") == n
    assert anzahl(eng, "SELECT schicht_id FROM sb_gasstaende ORDER BY id DESC LIMIT 1") is None
    assert anzahl(eng, "SELECT count(*) FROM audit WHERE aktion LIKE '%: Stand eingetragen'") == 4


def test_uebergabe_ohne_zwischenstand_unveraendert(env, monkeypatch):
    """Wer nichts zwischendurch einträgt, übergibt wie in 2.15.0 (Felder leer, Wert der letzten Übergabe als Hilfe)."""
    cfg, eng = env
    uhr, robert, roberto, mid, sid = _schicht_mit_meldung(cfg, eng, monkeypatch)
    robert.post("/ih/schichtbuch/einrichten/argon", data={"aktiv": "on", "anzahl": "1"})
    form = robert.get("/ih/schichtbuch/beenden").text
    assert "Vorbelegt" not in form and 'name="ar_0" required inputmode="decimal" class="field w-32 text-lg font-semibold"\n            value=""' in form
    uhr.stelle(2026, 12, 2, 18, 1)
    robert.post("/ih/schichtbuch/beenden", data={"schicht_id": sid, "ar_0": "100"})
    roberto.post("/ih/schichtbuch/beginnen", data={"team_id": _team_id(eng, "Blau"), "schichtfuehrer": "Roberto"})
    form = roberto.get("/ih/schichtbuch/beenden").text
    assert "bei der letzten Übergabe: 100 bar" in form and 'placeholder="100"' in form and "Vorbelegt" not in form
