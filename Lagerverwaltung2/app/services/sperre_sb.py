"""Schichtbuch ab 2.14.0: Verriegelung nach der Übergabe und Stand der Stickstoffbündel.

Verriegelung: Ist eine Schicht beendet (übergeben), lassen sich ihre Meldungen nicht mehr überschreiben. Ergänzungen und
Statuswechsel bleiben möglich – sie werden angehängt (Verlauf), nicht überschrieben. Eine Änderung an einer gesperrten
Meldung geht nur mit dem Passwort dessen, der sie angelegt hat, und mit Grund; „Schicht wieder öffnen“ nur mit dem
Passwort dessen, der übergeben hat. Beides steht im Verlauf und im Protokoll.

Stickstoff: in Schichtbuch → Einrichten ein- und ausschaltbar (``settings`` ``schichtbuch.stickstoff``). Eingeschaltet ist
der Stand jedes Bündels beim Schichtende Pflicht und wird der nächsten Schicht angezeigt.
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.engine import Connection

from ..db import sb_schichten, users
from .betrieb import check_pw, get_setting, set_setting
from .lager import fmt_num, parse_num

SETTING_N2 = "schichtbuch.stickstoff"
N2_STANDARD = {"aktiv": False, "buendel": ["Stickstoffbündel 1", "Stickstoffbündel 2"], "einheit": "bar", "mindest": None}


class SperrFehler(ValueError):
    pass


# ------------------------------------------------------------------ Verriegelung
def gesperrt(con: Connection, meldung: dict) -> dict | None:
    """Die beendete Schicht, zu der die Meldung gehört (dann gesperrt) – sonst None."""
    if not meldung or not meldung.get("schicht_id"):
        return None
    s = con.execute(select(sb_schichten.c.id, sb_schichten.c.beendet_am, sb_schichten.c.beendet_von)
                    .where(sb_schichten.c.id == meldung["schicht_id"])).mappings().first()
    return dict(s) if s and s["beendet_am"] else None


def passwort_von(con: Connection, request, username: str | None, passwort: str) -> None:
    """Passwort eines bestimmten Benutzers prüfen (mit Anmeldesperre gegen Durchprobieren). Wirft SperrFehler."""
    if not username:
        raise SperrFehler("Es ist nicht bekannt, wer den Eintrag angelegt hat – eine Änderung ist nicht möglich.")
    sperre, ip = request.app.state.anmeldesperre, (request.client.host if request.client else "?")
    if sperre.sperre_sekunden(ip, username):
        raise SperrFehler("Zu viele Fehlversuche. Bitte später erneut versuchen.")
    u = con.execute(select(users.c.pw_hash, users.c.aktiv).where(users.c.username == username)).mappings().first()
    if not u or not u["aktiv"] or not u["pw_hash"]:
        raise SperrFehler(f"Der Benutzer {username} ist nicht mehr aktiv – die Sperre lässt sich nicht aufheben.")
    if not check_pw(passwort or "", u["pw_hash"]):
        sperre.fehlschlag(ip, username)
        raise SperrFehler(f"Das Passwort von {username} ist falsch. Nichts geändert.")


# ------------------------------------------------------------------ Gasbündel (Stickstoff ab 2.14.0, Argon ab 2.15.0)
# Je Gas: Spalte in sb_schichten, Einstellung, Formularpräfix. Formularfelder: <präfix>_0, _1 … (Stand), <präfix>_an, <präfix>_bemerkung.
GASE = {
    "n2": {"titel": "Stickstoffbündel", "kurz": "N₂", "spalte": "stickstoff", "setting": "schichtbuch.stickstoff", "name": "Stickstoffbündel",
           "anzahl": 2, "pfad": "stickstoff"},
    "ar": {"titel": "Argonflaschenbündel", "kurz": "Ar", "spalte": "argon", "setting": "schichtbuch.argon", "name": "Argonbündel",
           "anzahl": 1, "pfad": "argon"},
}
SETTING_N2 = GASE["n2"]["setting"]


def _standard(gas: str) -> dict:
    g = GASE[gas]
    return {"aktiv": False, "buendel": standard_namen(gas, g["anzahl"]), "einheit": "bar", "mindest": None}


def standard_namen(gas: str, n: int) -> list[str]:
    name = GASE[gas]["name"]
    return [name] if n == 1 else [f"{name} {i + 1}" for i in range(n)]


def einstellung(con: Connection, gas: str) -> dict:
    try:
        w = json.loads(get_setting(con, GASE[gas]["setting"]) or "{}")
    except ValueError:
        w = {}
    std = _standard(gas)
    e = {**std, **{k: v for k, v in w.items() if k in std}}
    return {**e, "gas": gas, **{k: GASE[gas][k] for k in ("titel", "kurz", "pfad")}}


def alle_einstellungen(con: Connection) -> list[dict]:
    return [einstellung(con, g) for g in GASE]


def speichern(con: Connection, gas: str, aktiv: bool, buendel_text: str, einheit: str, mindest: str, anzahl: str = "") -> dict:
    """Anzahl Bündel im Käfig (Pflicht, wenn angegeben) und optionale Bezeichnungen (eine je Zeile, fehlende werden ergänzt)."""
    namen = []
    for z in (buendel_text or "").splitlines():
        z = " ".join(z.split())[:60]
        if z and z not in namen:
            namen.append(z)
    if (anzahl or "").strip():
        if not anzahl.strip().isdigit() or not 1 <= int(anzahl) <= 12:
            raise SperrFehler(f"{GASE[gas]['titel']}: Anzahl im Käfig bitte von 1 bis 12.")
        n = int(anzahl)
        std = standard_namen(gas, n)
        if not namen or namen == standard_namen(gas, len(namen)):  # Vorgabe-Namen: für die neue Anzahl neu nummerieren
            namen = std
        namen = (namen + [x for x in std if x not in namen])[:n]
        while len(namen) < n:
            namen.append(f"{GASE[gas]['name']} {len(namen) + 1}")
    if aktiv and not namen:
        raise SperrFehler(f"{GASE[gas]['titel']}: bitte mindestens ein Bündel angeben (Anzahl im Käfig).")
    if len(namen) > 12:
        raise SperrFehler("Höchstens 12 Bündel.")
    m = None
    if (mindest or "").strip():
        m = parse_num(mindest)
        if m is None or m < 0:
            raise SperrFehler("Warnung unter: bitte eine Zahl.")
    w = {"aktiv": bool(aktiv), "buendel": namen or _standard(gas)["buendel"], "einheit": " ".join((einheit or "").split())[:20] or "bar", "mindest": m}
    set_setting(con, GASE[gas]["setting"], json.dumps(w, ensure_ascii=False))
    return w


def aus_formular(f, einst: dict, hinweis: str = "Die Schicht ist noch nicht beendet.") -> dict:
    """Pflichtwerte aus dem Übergabeformular (bzw. dem Formular „Stand jetzt eintragen“)."""
    gas = einst["gas"]
    werte, fehlt = [], []
    an = f.get(f"{gas}_an")
    for i, name in enumerate(einst["buendel"]):
        roh = (f.get(f"{gas}_{i}") or "").strip()
        v = parse_num(roh) if roh else None
        if v is None or v < 0 or v > 100_000:
            fehlt.append(name)
            continue
        werte.append({"name": name, "wert": v, "angeschlossen": str(i) == an})  # nur bei mehreren Bündeln im Käfig abgefragt
    if fehlt:
        raise SperrFehler(f"{einst['titel']}: bitte den aktuellen Stand eintragen ({', '.join(fehlt)}). {hinweis}".strip())
    return {"werte": werte, "einheit": einst["einheit"], "bemerkung": (f.get(f"{gas}_bemerkung") or "").strip()[:500] or None}


def lesen(text: str | None) -> dict | None:
    if not text:
        return None
    try:
        d = json.loads(text)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("werte") else None


def als_text(d: dict | None) -> str:
    if not d:
        return ""
    return ", ".join(f"{w['name']}: {fmt_num(w['wert'])} {d.get('einheit') or ''}".strip() + (" (angeschlossen)" if w.get("angeschlossen") else "")
                     for w in d["werte"])


def zwischenstand(con: Connection, einst: dict, f, benutzer: str, schicht_id: int | None, zeit=None) -> dict:
    """Stand während der Schicht eintragen (ab 2.16.0). Wird angehängt; eine Korrektur ist ein neuer Eintrag."""
    from datetime import datetime

    from sqlalchemy import insert

    from ..db import sb_gasstaende
    d = aus_formular(f, einst, hinweis="")
    con.execute(insert(sb_gasstaende).values(gas=einst["gas"], schicht_id=schicht_id, zeit=zeit or datetime.now().replace(microsecond=0),
                                             benutzer=benutzer, daten=json.dumps(d, ensure_ascii=False)))
    return d


def verlauf(con: Connection, gas: str, n: int = 60) -> list[dict]:
    """Alle Stände dieses Gases, neueste zuerst: Übergaben (``art`` "uebergabe") und Zwischenstände während der Schicht
    (``art`` "zwischen", ab 2.16.0) – je mit Änderung zum vorherigen Eintrag. Felder: zeit, von, text (Schicht), team,
    team_farbe, schichtfuehrer, schicht_id, gas (Werte); beendet_am/beendet_von = zeit/von (wie bis 2.15.0)."""
    from ..db import sb_gasstaende, sb_teams, sb_zeiten
    from .schichtbuch import _mit_text, _schicht_select, bezeichnung
    spalte = getattr(sb_schichten.c, GASE[gas]["spalte"])
    ereignisse = []
    for s in (_mit_text(r) for r in con.execute(_schicht_select().where(spalte.is_not(None), sb_schichten.c.beendet_am.is_not(None))
                                                 .order_by(sb_schichten.c.beendet_am.desc()).limit(n + 1)).mappings()):
        if d := lesen(s[GASE[gas]["spalte"]]):
            ereignisse.append({"art": "uebergabe", "zeit": s["beendet_am"], "von": s["beendet_von"], "text": s["text"], "team": s["team"],
                               "team_farbe": s["team_farbe"], "schichtfuehrer": s["schichtfuehrer"], "schicht_id": s["id"], "gas": d})
    q = (select(sb_gasstaende, sb_schichten.c.datum, sb_schichten.c.schichtfuehrer, sb_zeiten.c.name.label("zname"), sb_zeiten.c.beginn,
                sb_zeiten.c.ende, sb_teams.c.name.label("team"), sb_teams.c.farbe.label("team_farbe"))
         .select_from(sb_gasstaende.outerjoin(sb_schichten, sb_schichten.c.id == sb_gasstaende.c.schicht_id)
                      .outerjoin(sb_zeiten, sb_zeiten.c.id == sb_schichten.c.zeit_id).outerjoin(sb_teams, sb_teams.c.id == sb_schichten.c.team_id))
         .where(sb_gasstaende.c.gas == gas).order_by(sb_gasstaende.c.zeit.desc(), sb_gasstaende.c.id.desc()).limit(n + 1))
    for r in con.execute(q).mappings():
        if d := lesen(r["daten"]):
            text = bezeichnung(r["datum"], {"name": r["zname"], "beginn": r["beginn"], "ende": r["ende"]}) if r["datum"] else ""
            ereignisse.append({"art": "zwischen", "zeit": r["zeit"], "von": r["benutzer"], "text": text, "team": r["team"],
                               "team_farbe": r["team_farbe"], "schichtfuehrer": r["schichtfuehrer"], "schicht_id": r["schicht_id"], "gas": d})
    ereignisse.sort(key=lambda e: e["zeit"], reverse=True)
    for i, e in enumerate(ereignisse[:n]):
        vorher = ereignisse[i + 1]["gas"] if i + 1 < len(ereignisse) else None
        alt = {w["name"]: w["wert"] for w in (vorher or {}).get("werte", [])}
        for w in e["gas"]["werte"]:
            w["diff"] = (w["wert"] - alt[w["name"]]) if w["name"] in alt else None
        e["beendet_am"], e["beendet_von"], e["n2"] = e["zeit"], e["von"], e["gas"]
    return ereignisse[:n]


# ------------------------------------------------------------------ alte Namen (2.14.0) – Stickstoff
def n2_einstellung(con: Connection) -> dict:
    return einstellung(con, "n2")


def n2_speichern(con: Connection, aktiv: bool, buendel_text: str, einheit: str, mindest: str) -> dict:
    return speichern(con, "n2", aktiv, buendel_text, einheit, mindest)


def n2_aus_formular(f, einst: dict) -> dict:
    return aus_formular(f, einst)


n2_lesen = lesen
n2_text = als_text


def n2_verlauf(con: Connection, n: int = 60) -> list[dict]:
    return verlauf(con, "n2", n)
