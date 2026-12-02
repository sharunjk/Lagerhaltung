// 2.14.0 im Browser mit Demodaten: Stickstoffbündel einschalten, Übergabe mit Pflichtfeld, Anzeige für die nächste Schicht,
// Meldung nach der Übergabe verriegelt (Änderung nur mit Passwort des Anlegenden), Schicht wieder öffnen nur mit Passwort,
// Stickstoff-Verlauf, ausschalten. Aufruf: node schichtbuch_2140.cjs <baseUrl> <ausgabe>
const { chromium, devices } = require("playwright");
const fs = require("fs");
const [BASE, OUT] = process.argv.slice(2);
fs.mkdirSync(OUT, { recursive: true });
const log = [];
const schritt = (name, ok, info = "") => { log.push({ name, ok, info }); console.log(`${ok ? "OK  " : "FAIL"} ${name} ${info}`); };
const klick = (page, sel) => Promise.all([page.waitForNavigation(), page.click(sel)]);
const text = async (page, sel = "main") => (await page.textContent(sel)) || "";
async function login(page, name, pw) {
  await page.goto(BASE + "/login");
  await page.fill("input[name=username]", name);
  await page.fill("input[name=passwort]", pw);
  await klick(page, "form button");
}
(async () => {
  const browser = await chromium.launch();
  const fehler = [];
  const neu = async (opt = { viewport: { width: 1440, height: 900 } }) => {
    const p = await (await browser.newContext(opt)).newPage();
    p.on("pageerror", (e) => fehler.push(e.message));
    p.on("console", (m) => { if (m.type() === "error") fehler.push(m.text()); });
    p.on("dialog", (d) => d.accept());
    return p;
  };
  const a = await neu();
  await login(a, "admin", "Demo-Passwort-1");
  await a.goto(BASE + "/einstellungen?tab=allgemein");
  await a.check("input[name=cmms_aktiv]");
  await klick(a, "form[action='/einstellungen/allgemein'] button");
  await a.goto(BASE + "/einstellungen?tab=benutzer");
  await a.fill("form[action='/benutzer/speichern'] input[name=username]", "schichtf2");
  await a.fill("form[action='/benutzer/speichern'] input[name=passwort]", "Test-Passwort-2");
  await a.selectOption("select[name=rolle]", "keine");
  await a.selectOption("select[name=rolle_ih]", "schichtfuehrer");
  await klick(a, "form[action='/benutzer/speichern'] button:has-text('Speichern')");

  // Stickstoff einschalten
  await a.goto(BASE + "/ih/schichtbuch/einrichten");
  await a.check("#stickstoff input[name=aktiv]");
  await a.fill("#stickstoff textarea[name=buendel]", "Stickstoffbündel 1\nStickstoffbündel 2");
  await a.fill("#stickstoff input[name=mindest]", "50");
  await a.locator("#stickstoff").screenshot({ path: `${OUT}/01_einrichten.png` });
  await klick(a, "#stickstoff button:has-text('Speichern')");
  schritt("Stickstoff eingeschaltet", (await text(a)).includes("eingeschaltet"));

  // Schicht, Meldung, Übergabe mit Pflichtfeld
  await a.goto(BASE + "/ih/schichtbuch");
  const beg = a.locator("form[action='/ih/schichtbuch/beginnen']").first();
  await Promise.all([a.waitForNavigation(), beg.locator("button").last().click()]);
  await a.goto(BASE + "/ih/schichtbuch/neu");
  await a.fill("input[name=titel]", "Kompressor K-1 laut");
  await klick(a, "button:has-text('Speichern und Meldung öffnen')");
  const mid = a.url().match(/meldung\/(\d+)/)[1];
  await a.goto(BASE + "/ih/schichtbuch/beenden");
  await a.click("button:has-text('Schicht beenden und übergeben')");
  await a.waitForTimeout(300);
  schritt("Ohne Stickstoffstand: Formular wird nicht abgeschickt", a.url().endsWith("/ih/schichtbuch/beenden")
    && await a.evaluate(() => !document.querySelector("input[name=n2_0]").checkValidity()));
  await a.fill("input[name=n2_0]", "185");
  await a.fill("input[name=n2_1]", "45");
  await a.check("input[name=n2_an][value='0']");
  await a.fill("input[name=n2_bemerkung]", "Bündel 2 bald tauschen");
  await a.locator("#stickstoff").screenshot({ path: `${OUT}/02_uebergabe_stickstoff.png` });
  await klick(a, "button:has-text('Schicht beenden und übergeben')");
  let t = await a.textContent("#stickstoff");
  schritt("Dashboard zeigt Stand der Bündel, Warnung unter 50", t.includes("185 bar") && t.includes("45 bar") && t.includes("unter 50") && t.includes("angeschlossen"));
  await a.screenshot({ path: `${OUT}/03_dashboard.png`, fullPage: true });

  // Verriegelung: zweiter Schichtführer will ändern
  const b = await neu();
  await login(b, "schichtf2", "Test-Passwort-2");
  await b.goto(BASE + `/ih/schichtbuch/meldung/${mid}`);
  schritt("Meldung als verriegelt gekennzeichnet", (await text(b)).includes("verriegelt seit Übergabe"));
  await klick(b, "a:has-text('Ändern (Passwort nötig)')");
  await b.fill("input[name=titel]", "Kompressor K-1 laut (Lager)");
  await b.fill("input[name=grund]", "Ergänzung Ort");
  await b.fill("input[name=passwort_anleger]", "Test-Passwort-2");
  await klick(b, "button:has-text('Änderungen speichern')");
  schritt("Eigenes Passwort reicht nicht", (await text(b)).includes("Passwort von admin ist falsch"));
  await b.screenshot({ path: `${OUT}/04_verriegelt.png`, fullPage: false });
  await b.fill("input[name=passwort_anleger]", "Demo-Passwort-1");
  await klick(b, "button:has-text('Änderungen speichern')");
  t = await text(b);
  schritt("Mit Passwort des Anlegenden geändert und im Verlauf", t.includes("Kompressor K-1 laut (Lager)") && t.includes("freigegeben mit dem Passwort von admin"));
  // Wieder öffnen nur mit Passwort
  await b.goto(BASE + "/ih/schichtbuch");
  if (await b.locator("summary:has-text('Schicht wieder öffnen')").count()) {
    await b.click("summary:has-text('Schicht wieder öffnen')");
    await b.fill("form[action='/ih/schichtbuch/wieder-oeffnen'] input[name=passwort]", "Test-Passwort-2");
    await klick(b, "form[action='/ih/schichtbuch/wieder-oeffnen'] button");
    schritt("Wieder öffnen mit falschem Passwort abgelehnt", (await text(b)).includes("ist falsch"));
  } else schritt("Wieder öffnen angeboten", false);
  await b.goto(BASE + "/ih/schichtbuch/stickstoff");
  schritt("Stickstoff-Verlauf", (await text(b)).includes("Stickstoffbündel 1: 185 bar"));
  // ausschalten
  await a.goto(BASE + "/ih/schichtbuch/einrichten");
  await a.uncheck("#stickstoff input[name=aktiv]");
  await klick(a, "#stickstoff button:has-text('Speichern')");
  await a.goto(BASE + "/ih/schichtbuch");
  schritt("Ausgeschaltet: keine Anzeige mehr", (await a.locator("#stickstoff").count()) === 0);
  const h = await neu({ ...devices["Pixel 5"] });
  await login(h, "schichtf2", "Test-Passwort-2");
  for (const pfad of [`/ih/schichtbuch/meldung/${mid}/bearbeiten`, "/ih/schichtbuch/stickstoff"]) {
    await h.goto(BASE + pfad);
    const breit = await h.evaluate(() => document.documentElement.scrollWidth);
    schritt(`Handy ohne seitliches Scrollen ${pfad}`, breit <= 393 + 2, String(breit));
  }
  await browser.close();
  schritt("Keine JS-Fehler", fehler.length === 0, fehler.join(" | "));
  fs.writeFileSync(`${OUT}/ergebnis.json`, JSON.stringify(log, null, 1));
  process.exit(log.every((s) => s.ok) ? 0 : 1);
})().catch((e) => { console.error(e); process.exit(2); });
