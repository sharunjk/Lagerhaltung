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


# ------------------------------------------------------------------ Stickstoffbündel
def n2_einstellung(con: Connection) -> dict:
    try:
        w = json.loads(get_setting(con, SETTING_N2) or "{}")
    except ValueError:
        w = {}
    return {**N2_STANDARD, **{k: v for k, v in w.items() if k in N2_STANDARD}}


def n2_speichern(con: Connection, aktiv: bool, buendel_text: str, einheit: str, mindest: str) -> dict:
    namen = []
    for z in (buendel_text or "").splitlines():
        z = " ".join(z.split())[:60]
        if z and z not in namen:
            namen.append(z)
    if aktiv and not namen:
        raise SperrFehler("Bitte mindestens ein Stickstoffbündel eintragen (ein Name je Zeile).")
    if len(namen) > 12:
        raise SperrFehler("Höchstens 12 Stickstoffbündel.")
    m = None
    if (mindest or "").strip():
        m = parse_num(mindest)
        if m is None or m < 0:
            raise SperrFehler("Mindeststand: bitte eine Zahl.")
    w = {"aktiv": bool(aktiv), "buendel": namen or N2_STANDARD["buendel"], "einheit": " ".join((einheit or "").split())[:20] or "bar", "mindest": m}
    set_setting(con, SETTING_N2, json.dumps(w, ensure_ascii=False))
    return w


def n2_aus_formular(f, einst: dict) -> dict:
    """Pflichtwerte aus dem Übergabeformular: n2_0, n2_1 … (Zahl), n2_an (Index des angeschlossenen Bündels), n2_bemerkung."""
    werte, fehlt = [], []
    an = f.get("n2_an")
    for i, name in enumerate(einst["buendel"]):
        roh = (f.get(f"n2_{i}") or "").strip()
        v = parse_num(roh) if roh else None
        if v is None or v < 0 or v > 100_000:
            fehlt.append(name)
            continue
        werte.append({"name": name, "wert": v, "angeschlossen": str(i) == an})
    if fehlt:
        raise SperrFehler(f"Stickstoffbündel: bitte den aktuellen Stand eintragen ({', '.join(fehlt)}). Die Schicht ist noch nicht beendet.")
    return {"werte": werte, "einheit": einst["einheit"], "bemerkung": (f.get("n2_bemerkung") or "").strip()[:500] or None}


def n2_lesen(text: str | None) -> dict | None:
    if not text:
        return None
    try:
        d = json.loads(text)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("werte") else None


def n2_text(d: dict | None) -> str:
    if not d:
        return ""
    return ", ".join(f"{w['name']}: {fmt_num(w['wert'])} {d.get('einheit') or ''}".strip() + (" (angeschlossen)" if w.get("angeschlossen") else "")
                     for w in d["werte"])


def n2_verlauf(con: Connection, n: int = 60) -> list[dict]:
    """Letzte Übergaben mit Stickstoffstand, neueste zuerst (mit Änderung zur vorherigen)."""
    from .schichtbuch import _mit_text, _schicht_select
    rows = [_mit_text(r) for r in con.execute(_schicht_select().where(sb_schichten.c.stickstoff.is_not(None), sb_schichten.c.beendet_am.is_not(None))
                                               .order_by(sb_schichten.c.beendet_am.desc()).limit(n + 1)).mappings()]
    out = []
    for i, s in enumerate(rows[:n]):
        d = n2_lesen(s["stickstoff"])
        if not d:
            continue
        vorher = n2_lesen(rows[i + 1]["stickstoff"]) if i + 1 < len(rows) else None
        alt = {w["name"]: w["wert"] for w in (vorher or {}).get("werte", [])}
        for w in d["werte"]:
            w["diff"] = (w["wert"] - alt[w["name"]]) if w["name"] in alt else None
        s["n2"] = d
        out.append(s)
    return out
