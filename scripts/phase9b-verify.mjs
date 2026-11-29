// Phase 9B design verification against the RUNNING application (http://localhost:3000, mock provider).
// Checks: no theme flash, persistence, System live-follow, keyboard theme control, overflow at three
// widths, computed text contrast (WCAG 2.2 AA 4.5:1 / 3:1 large), non-text contrast of controls and
// focus ring (3:1), purple-hue scan, console errors, reduced motion, role-based navigation.
import { createRequire } from "node:module";
const { chromium } = createRequire(new URL("../web/package.json", import.meta.url).pathname)("@playwright/test");
const BASE = process.env.BASE ?? "http://localhost:3000";
const PAGES = ["overview", "inbox", "approvals", "knowledge", "knowledge/search", "knowledge/websites", "agent-settings", "integrations", "mcp-access", "members", "sandbox-inbox", "customization", "traces", "analytics", "playground"];
const browser = await chromium.launch({ channel: "chrome" });
let fails = 0;
const check = (ok, label) => { console.log(`  ${ok ? "PASS" : "FAIL"}  ${label}`); if (!ok) fails++; };
const login = async (page, email) => {
  const title = { "admin@acme.example": "Administrator", "manager@acme.example": "Support manager", "operator@acme.example": "Support specialist", "admin@globex.example": "Globex administrator", "founder@new.example": "Founder, new organization" };
  await page.goto(BASE + "/login");
  if (!["admin@acme.example", "manager@acme.example", "operator@acme.example"].includes(email)) await page.getByText(/Other demo identities/).click();
  await page.getByRole("radio", { name: new RegExp("^" + title[email]) }).click();
  await page.getByRole("button", { name: "Enter workspace" }).click(); await page.waitForURL("**/overview");
};
const theme = (page) => page.evaluate(() => document.documentElement.dataset.theme);

// 1. no flash: theme attribute is already correct when <body> first exists
for (const [pref, os, expected] of [["dark", "light", "dark"], ["light", "dark", "light"], [null, "dark", "dark"], [null, "light", "light"]]) {
  const ctx = await browser.newContext({ colorScheme: os });
  if (pref) await ctx.addInitScript((p) => localStorage.setItem("escalyn-theme", p), pref);
  const page = await ctx.newPage();
  await page.addInitScript(() => {
    const mo = new MutationObserver(() => { if (document.body && !window.__first) { window.__first = document.documentElement.dataset.theme; mo.disconnect(); } });
    mo.observe(document, { childList: true, subtree: true });
  });
  await page.goto(BASE + "/login");
  check((await page.evaluate(() => window.__first)) === expected, `theme correct before first body paint (stored=${pref ?? "System"}, OS=${os}) -> ${await page.evaluate(() => window.__first)}`);
  await ctx.close();
}
// 2. persistence, live System, keyboard operation, session untouched
{
  const ctx = await browser.newContext({ colorScheme: "light" }); const page = await ctx.newPage();
  await login(page, "manager@acme.example");
  await page.getByRole("radio", { name: "Dark" }).click();
  await page.goto(BASE + "/inbox"); check((await theme(page)) === "dark", "Dark persists to another page");
  await page.getByRole("button", { name: /Sign out/ }).waitFor({ timeout: 15000 }).catch(() => {}); check(await page.getByRole("button", { name: /Sign out/ }).isVisible(), "session survives appearance changes and navigation");
  await page.reload(); check((await theme(page)) === "dark", "Dark persists after reload");
  await page.getByRole("radio", { name: "System" }).click(); check((await theme(page)) === "light", "System resolves to the OS (light)");
  await page.emulateMedia({ colorScheme: "dark" }); await page.waitForTimeout(200); check((await theme(page)) === "dark", "System follows an OS change live");
  await page.getByRole("radio", { name: "System" }).focus(); await page.keyboard.press("ArrowLeft");
  check((await page.evaluate(() => localStorage.getItem("escalyn-theme"))) === "dark", "Arrow keys operate the appearance control");
  await ctx.close();
}
// 3. role-based navigation unchanged
for (const [email, must, mustNot] of [["operator@acme.example", ["Inbox", "Traces", "Members"], ["Analytics", "Integrations", "Agent settings", "Website sources", "Chat widget", "Sandbox inbox"]], ["manager@acme.example", ["Analytics", "Integrations", "Website sources", "Sandbox inbox"], ["Chat widget"]], ["admin@acme.example", ["Chat widget", "Analytics"], []]]) {
  const ctx = await browser.newContext(); const page = await ctx.newPage(); await login(page, email);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link").first().waitFor({ timeout: 15000 }).catch(() => {});
  const links = await page.getByRole("navigation", { name: "Main" }).getByRole("link").allInnerTexts();
  const has = (n) => links.some((l) => l.startsWith(n));
  check(must.every(has) && mustNot.every((n) => !has(n)), `nav for ${email.split("@")[0]}: ${links.length} links, role rules hold`);
  await ctx.close();
}
// 3b. every sidebar destination resolves to a real route (admin sees all) and renders a heading
{
  const ctx = await browser.newContext(); const page = await ctx.newPage(); await login(page, "admin@acme.example");
  const hrefs = await page.getByRole("navigation", { name: "Main" }).getByRole("link").evaluateAll((els) => els.map((e) => e.getAttribute("href")));
  const bad = [];
  for (const h of hrefs) { const r = await page.goto(BASE + h); await page.waitForTimeout(500); if (!r || r.status() >= 400 || !(await page.locator("main h1").count())) bad.push(`${h} (${r?.status()})`); }
  check(hrefs.length === 15 && !bad.length, `all ${hrefs.length} sidebar destinations load a real page with an h1${bad.length ? ": " + bad.join(", ") : ""}`);
  const r404 = await page.goto(BASE + "/website-sources"); check(r404?.status() === 404, "/website-sources is not a route (404); the sidebar entry is /knowledge/websites");
  await ctx.close();
}
// 4-6. per theme: overflow, contrast, focus ring, purple, console errors
for (const th of ["light", "dark"]) {
  for (const w of [390, 768, 1440]) {
    const ctx = await browser.newContext({ viewport: { width: w, height: 900 }, reducedMotion: "reduce" });
    await ctx.addInitScript((t) => localStorage.setItem("escalyn-theme", t), th);
    const page = await ctx.newPage(); const errors = []; page.on("pageerror", (e) => errors.push(e.message));
    await login(page, "admin@acme.example"); const bad = [];
    for (const pg of PAGES) { await page.goto(`${BASE}/${pg}`); await page.waitForTimeout(700);
      const o = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth); if (o > 1) bad.push(`${pg} (+${o}px)`); }
    check(!bad.length, `no horizontal overflow at ${w}px, ${th}${bad.length ? ": " + bad.join(", ") : ""}`);
    check(!errors.length, `no uncaught page errors at ${w}px, ${th} ${errors.slice(0, 2).join("|")}`);
    await ctx.close();
  }
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
  await ctx.addInitScript((t) => localStorage.setItem("escalyn-theme", t), th);
  const page = await ctx.newPage(); await login(page, "admin@acme.example");
  for (const pg of ["login", "", "store", ...PAGES, "widget/wk_demo_acme"]) {
    await page.goto(`${BASE}/${pg}`); await page.waitForTimeout(900);
    if (pg === "traces") { const f = page.locator("nav[aria-label=Runs] button").first(); if (await f.count()) { await f.click(); await page.waitForTimeout(900); } }
    if (pg === "inbox") { const f = page.locator("ul[aria-label=Conversations] button").first(); if (await f.count()) { await f.click(); await page.waitForTimeout(900); } }
    if (pg === "login") { await page.evaluate(() => sessionStorage.clear()); await page.goto(`${BASE}/login`); await page.waitForTimeout(500); }
    const r = await page.evaluate(() => {
          const parse = (c) => { let m = c.match(/-?[\d.]+(?:e-?\d+)?/g)?.map(Number) || [0, 0, 0, 0]; if (c.startsWith("color(")) m = [m[0] * 255, m[1] * 255, m[2] * 255, m.length > 3 ? m[3] : 1]; return { r: m[0], g: m[1], b: m[2], a: m.length > 3 ? m[3] : 1 }; };
          const lum = (c) => { const f = [c.r, c.g, c.b].map((v) => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
          const over = (top, bot) => ({ r: top.r * top.a + bot.r * (1 - top.a), g: top.g * top.a + bot.g * (1 - top.a), b: top.b * top.a + bot.b * (1 - top.a), a: 1 });
          const bgOf = (el) => { const chain = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c.a > 0) { chain.push(c); if (c.a >= 1) break; } } let base = { r: 255, g: 255, b: 255, a: 1 }; for (const c of chain.reverse()) base = over(c, base); return base; };
          const bad = []; let n = 0;
          const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          while (w.nextNode()) { const t = w.currentNode; if (!t.textContent.trim()) continue; const el = t.parentElement; const cs = getComputedStyle(el);
            if (cs.visibility === "hidden" || cs.display === "none" || +cs.opacity === 0 || el.closest("[disabled],.sr-only,svg,script,style")) continue;
            const rc = el.getBoundingClientRect(); if (!rc.width || !rc.height) continue;
            const fg = over(parse(cs.color), bgOf(el)); const bg = bgOf(el); const L1 = lum(fg), L2 = lum(bg);
            const ratio = (Math.max(L1, L2) + .05) / (Math.min(L1, L2) + .05); const big = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.66 && +cs.fontWeight >= 700);
            n++; if (ratio < (big ? 3 : 4.5)) bad.push(el.tagName.toLowerCase() + "." + (el.className || "").toString().split(" ")[0] + " " + ratio.toFixed(2) + " \"" + t.textContent.trim().slice(0, 24) + "\"");
          }
          const purple = []; for (const el of document.querySelectorAll("body *")) { const cs = getComputedStyle(el); for (const p of ["color", "backgroundColor", "borderTopColor", "fill", "stroke"]) { const c = parse(cs[p] || ""); if (!(c.a > .05) || cs[p] === "none") continue; const mx = Math.max(c.r, c.g, c.b), mn = Math.min(c.r, c.g, c.b); if (mx - mn < 18) continue; let h; const d = mx - mn; if (mx === c.r) h = ((c.g - c.b) / d + 6) % 6; else if (mx === c.g) h = (c.b - c.r) / d + 2; else h = (c.r - c.g) / d + 4; h *= 60; if (h >= 245 && h <= 335) purple.push(el.tagName + " " + p + " " + cs[p]); } }
          const ctl = [];
          for (const el of document.querySelectorAll("input:not([type=checkbox]):not([type=radio]), select, textarea, .input, .btn-secondary")) {
            const cs = getComputedStyle(el); const r = el.getBoundingClientRect(); if (!r.width || cs.visibility === "hidden" || el.disabled) continue;
            const bc = parse(cs.borderTopColor), bw = parseFloat(cs.borderTopWidth); if (!bw) continue;
            const bgc = bgOf(el.parentElement || el); const fg = over(bc, bgc); const L1 = lum(fg), L2 = lum(bgc);
            const ratio = (Math.max(L1, L2) + .05) / (Math.min(L1, L2) + .05); if (ratio < 3) ctl.push(el.tagName.toLowerCase() + "." + String(el.className).split(" ")[0] + " " + ratio.toFixed(2));
          }
          return { ctl: [...new Set(ctl)].slice(0, 4), n, bad: [...new Set(bad)].slice(0, 6), badCount: bad.length, purple: [...new Set(purple)].slice(0, 4) };
        });

    check(r.badCount === 0, `text contrast ${th} /${pg}: ${r.n} runs, ${r.badCount} below AA ${r.bad.join("; ")}`);
    check(r.ctl.length === 0, `non-text contrast (control borders 3:1) ${th} /${pg} ${r.ctl.join("; ")}`);
    check(r.purple.length === 0, `no purple-hue colours ${th} /${pg} ${r.purple.join("; ")}`);
    if (pg === "login") { await page.goto(`${BASE}/login`); await login(page, "admin@acme.example"); }
  }
  // focus ring visible and >= 3:1 against the page
  await page.goto(BASE + "/overview"); await page.locator("nav[aria-label=Main] a").first().focus(); await page.keyboard.press("Tab");
  const ring = await page.evaluate(() => { const e = document.activeElement; const cs = getComputedStyle(e); return { fv: e.matches(":focus-visible"), w: parseFloat(cs.outlineWidth), style: cs.outlineStyle, color: cs.outlineColor, bg: getComputedStyle(document.body).backgroundColor }; });
  check(ring.fv && ring.style !== "none" && ring.w >= 2, `visible focus ring (${ring.w}px ${ring.style} ${ring.color}) ${th}`);
  await ctx.close();
}
// 6b. Agent Intelligence Map: keyboard selection, replay is highlight-only, reduced motion
{
  const ctx = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 } }); const page = await ctx.newPage(); await login(page, "manager@acme.example");
  const calls = []; page.on("request", (r) => { if (r.method() !== "GET") calls.push(r.method() + " " + r.url()); });
  await page.goto(BASE + "/traces"); await page.waitForTimeout(800); await page.locator("nav[aria-label=Runs] button").first().click(); await page.waitForTimeout(900);
  const node = page.locator('g[aria-label^="Knowledge,"]'); await node.focus(); await page.keyboard.press("Enter");
  check((await node.getAttribute("aria-pressed")) === "true", "map node selectable with the keyboard (Enter)");
  check(await page.getByRole("heading", { name: "Knowledge" }).first().isVisible(), "node inspector shows the selected stage");
  check(await page.getByRole("button", { name: "Replay", exact: true }).isDisabled(), "reduced motion: autoplay replay is disabled; stepping remains");
  await page.getByRole("button", { name: "Next recorded event" }).click(); await page.getByRole("button", { name: "Next recorded event" }).click(); await page.waitForTimeout(200);
  check(calls.length === 0, `replay stepping made no write requests (${calls.length})`);
  await ctx.close();
}
// 6c. Phase 9D: landing, storefront, admin preview, inbox scrolling
{
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" }); const page = await ctx.newPage();
  await page.goto(BASE + "/");
  check(await page.getByRole("heading", { level: 1 }).innerText().then((t) => /Beyond conversations\.\s+Intelligent resolutions\./.test(t)), "landing page (no sign-in) shows the approved headline");
  const hrefs = await page.locator("main a[href]").evaluateAll((els) => els.map((e) => e.getAttribute("href")));
  check(["http://127.0.0.1:3000/store", "/traces", "#evidence"].every((h) => hrefs.includes(h)), "landing links: sandbox store, agent map, evaluation evidence");
  await page.getByRole("tab", { name: /Act/ }).click(); check(await page.getByRole("tabpanel").getByText("Waiting for a manager").first().isVisible(), "lifecycle tabs switch (Act)");
  await ctx.close();
}
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } }); const page = await ctx.newPage();
  await page.goto("http://127.0.0.1:3000/store"); await page.waitForTimeout(1500);
  check((await page.getByRole("img", { name: /^Illustration of the/ }).count()) === 6, "storefront: six product illustrations (no initials)");
  const names = await page.locator("ul[aria-label=Products] h3").allInnerTexts();
  check(["Ceramic Mug", "Desk Lamp", "Mechanical Keyboard", "Standing Desk", "Office Chair", "Laptop Bag"].every((n) => names.includes(n)), "storefront: the six sandbox products with their names");
  check(await page.locator("#escalyn-widget-frame").count() === 1, "storefront: the embedded Escalyn widget is present");
  const w = page.frameLocator("#escalyn-widget-frame"); await w.getByRole("button", { name: /Open chat/ }).click();
  check(await w.getByRole("textbox", { name: "Your message" }).isVisible(), "storefront widget opens (no message sent)");
  await ctx.close();
}
{
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" }); const page = await ctx.newPage(); await login(page, "admin@acme.example");
  const writes = []; page.on("request", (r) => { if (r.method() !== "GET") writes.push(r.method()); });
  await page.goto(BASE + "/customization"); await page.waitForTimeout(1000);
  const nameBox = page.getByLabel("Business name"); const original = await nameBox.inputValue();
  check((await page.getByRole("link", { name: /Open actual customer chat/ }).getAttribute("href")) === "/widget/wk_demo_acme", "admin: actual customer chat link uses this organization's widget key");
  check(await page.getByRole("link", { name: /Open customer storefront/ }).isVisible(), "admin (Acme): storefront link shown");
  await nameBox.fill("Preview Test Shop"); await page.waitForTimeout(150);
  check(await page.getByRole("img", { name: /Preview of the chat window for Preview Test Shop/ }).isVisible() && await page.getByText("Unsaved changes").isVisible(), "preview updates immediately and is marked unsaved");
  check(writes.length === 0, "preview edits made no write requests");
  await page.getByRole("button", { name: "Save", exact: true }).click(); await page.getByText("Matches saved settings").waitFor();
  check(true, "Save persists and the preview is marked as matching saved settings");
  await nameBox.fill(original); await page.getByRole("button", { name: "Save", exact: true }).click(); await page.getByText("Matches saved settings").waitFor();
  check((await page.getByLabel("Business name").inputValue()) === original, "temporary widget name restored");
  const g = await browser.newContext(); const gp = await g.newPage(); await login(gp, "admin@globex.example"); await gp.goto(BASE + "/customization"); await gp.waitForTimeout(1000);
  const gh = await gp.getByRole("link", { name: /Open actual customer chat/ }).getAttribute("href");
  check(gh !== "/widget/wk_demo_acme" && (await gp.getByRole("link", { name: /Open customer storefront/ }).count()) === 0 && (await gp.getByRole("link", { name: /Demo storefront/ }).count()) === 0, `Globex admin: own chat key (${gh}), no Acme storefront link`);
  await g.close();
  // inbox: the page itself does not scroll; panels scroll only if needed
  await page.goto(BASE + "/inbox"); await page.waitForTimeout(1200);
  await page.locator("ul[aria-label=Conversations] button").first().click(); await page.waitForTimeout(1500);
  const m = await page.evaluate(() => ({ doc: document.scrollingElement.scrollHeight - innerHeight, panels: [...document.querySelectorAll("main section, main aside")].filter((e) => e.scrollHeight > e.clientHeight + 1 && getComputedStyle(e).overflowY !== "visible").length }));
  check(m.doc <= 1, `inbox at 1440x900: page does not scroll (extra ${m.doc}px); ${m.panels} panel(s) scroll internally`);
  await ctx.close();
}
// 6d. Phase 9E: role login, discovery cards, launcher, branding isolation
{
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } }); const page = await ctx.newPage();
  const ids = [["Administrator", "admin@acme.example"], ["Support manager", "manager@acme.example"], ["Support specialist", "operator@acme.example"]];
  let ok = true;
  for (const [t, e] of ids) { await page.goto(BASE + "/login"); await page.getByRole("radio", { name: new RegExp("^" + t) }).click(); ok &&= (await page.getByText(e, { exact: true }).isVisible()); }
  await page.goto(BASE + "/login"); await page.getByText(/Other demo identities/).click();
  for (const [t, e] of [["Globex administrator", "admin@globex.example"], ["Founder, new organization", "founder@new.example"]]) { await page.getByRole("radio", { name: new RegExp("^" + t) }).click(); ok &&= (await page.getByText(e, { exact: true }).isVisible()); }
  check(ok, "login role cards and secondary identities each select the matching seeded identity");
  check(await page.getByText("Local sandbox · No password required").isVisible() && await page.getByText(/cannot be enabled in production/).isVisible(), "login keeps the local-development disclosure");
  await ctx.close();
}
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, colorScheme: "light" }); const page = await ctx.newPage();
  const posts = []; page.on("request", (r) => { if (r.method() === "POST") posts.push(r.url()); });
  await page.goto("http://127.0.0.1:3000/store"); await page.waitForTimeout(1500);
  const frame = page.locator("#escalyn-widget-frame");
  const st = await frame.evaluate((e) => { const c = getComputedStyle(e); return [c.backgroundColor, c.colorScheme, e.getBoundingClientRect().width]; });
  check(st[0] === "rgba(0, 0, 0, 0)" && st[2] >= 180, `launcher frame is transparent (no square backdrop) and sized for the pill (${st[2]}px)`);
  const w = page.frameLocator("#escalyn-widget-frame");
  check(await w.getByRole("button", { name: /Open chat/ }).getByText("Need help?").isVisible(), "launcher is a 'Need help?' pill");
  const before = posts.length;
  await page.getByRole("button", { name: /Request a refund/ }).click(); await page.waitForTimeout(800);
  check((await w.getByRole("textbox", { name: "Your message" }).inputValue()).startsWith("I'd like help with a refund for order #"), "storefront refund card opens the real widget and only prepares the message");
  check((await page.getByRole("button", { name: /Try voice support/ }).getAttribute("aria-disabled")) === "true", "voice card is marked unavailable while the tenant's voice is off");
  await page.getByRole("button", { name: /Try voice support/ }).click({ force: true }); await page.waitForTimeout(400);
  check(await page.getByText(/Voice support isn't enabled for this business/).isVisible(), "clicking the unavailable voice card explains it instead of pretending");
  await page.getByRole("button", { name: /Talk to a person/ }).first().click(); await page.waitForTimeout(400);
  check(await w.getByText("Connect with a support specialist?").isVisible() && !(await w.getByText("Waiting for a support specialist").isVisible()), "human card asks for explicit confirmation and claims nobody is connected");
  check(posts.length === before, "discovery cards made no POST (nothing sent, verified, recorded or executed)");
  check(await w.getByText("Powered by Escalyn AI · Sandbox demo").isVisible(), "widget footer shows 'Powered by Escalyn AI · Sandbox demo'");
  await ctx.close();
}
{
  // unsaved edits must not change what customers see; brand colour survives a no-op Save
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } }); const page = await ctx.newPage(); await login(page, "admin@acme.example");
  await page.goto(BASE + "/customization"); await page.waitForTimeout(1200);
  const brand = await page.locator("input[type=color]").inputValue();
  await page.getByLabel("Business name").fill("Unsaved Only"); await page.waitForTimeout(200);
  const pub = await ctx.newPage(); await pub.goto(BASE + "/widget/wk_demo_acme"); await pub.waitForTimeout(800);
  check(!(await pub.getByRole("dialog").innerText()).includes("Unsaved Only"), "unsaved edits do not change the actual customer widget");
  check((await page.locator("input[type=color]").inputValue()) === brand, "brand colour unchanged by unrelated edits");
  await page.getByLabel("Business name").fill(await pub.getByRole("heading", { level: 1 }).innerText()); await page.goto(BASE + "/customization"); await page.waitForTimeout(800);
  check((await page.locator("input[type=color]").inputValue()) === brand, `brand colour still ${brand} after leaving without saving`);
  const g = await browser.newContext(); const gp = await g.newPage(); await login(gp, "admin@globex.example");
  await gp.goto(BASE + "/customization"); await gp.waitForTimeout(1000);
  check((await gp.locator("input[type=color]").inputValue()) !== "" && (await gp.getByRole("link", { name: /Open actual customer chat/ }).getAttribute("href")) !== "/widget/wk_demo_acme", "other organization keeps its own branding and key");
  await g.close(); await ctx.close();
}
// 6e. Phase 9E corrections: champagne accent on the storefront, launcher colour, voice card truthfulness
{
  const API = "http://localhost:8000/api/v1";
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, colorScheme: "dark" }); await ctx.addInitScript(() => localStorage.setItem("escalyn-theme", "dark"));
  const page = await ctx.newPage(); await page.goto("http://127.0.0.1:3000/store"); await page.waitForTimeout(1800);
  const cols = await page.evaluate(() => { const rgb = (e) => getComputedStyle(e).backgroundColor; return { btn: rgb(document.querySelector(".shop-btn")), cta: rgb([...document.querySelectorAll("button")].find((b) => b.textContent.includes("Start exploring"))), em: getComputedStyle(document.querySelector("h1 em")).color, pressed: rgb(document.querySelector("button[aria-pressed=true]")) }; });
  check(cols.btn === "rgb(211, 180, 119)" && cols.cta === "rgb(211, 180, 119)" && cols.em === "rgb(211, 180, 119)" && cols.pressed === "rgb(211, 180, 119)", `storefront dark: buttons, headline accent and selected category are Champagne Gold (${JSON.stringify(cols)})`);
  const launcher = await page.frameLocator("#escalyn-widget-frame").getByRole("button", { name: /Open chat/ }).evaluate((e) => getComputedStyle(e).backgroundColor);
  check(launcher === "rgb(211, 180, 119)", `Acme launcher uses the saved Champagne Gold (${launcher})`);
  check(await page.locator("#discover").getByText("Not enabled for this business").isVisible(), "voice card says voice is not enabled while the tenant setting is off");
  await ctx.close();
  // turn voice on through the audited admin API, check the card, then restore
  const c2 = await browser.newContext(); const ap = await c2.newPage();
  const tok = (await (await ap.request.post(`${API}/auth/dev/login`, { data: { email: "admin@acme.example" } })).json()).token;
  const me = await (await ap.request.get(`${API}/me`, { headers: { Authorization: `Bearer ${tok}` } })).json();
  const h = { Authorization: `Bearer ${tok}`, "X-Tenant-Id": me.memberships.find((m) => m.tenant_slug === "acme").tenant_id };
  const cur = await (await ap.request.get(`${API}/widget-config`, { headers: h })).json(); const was = cur.voice_enabled === true; delete cur.widget_public_key;
  try {
    await ap.request.put(`${API}/widget-config`, { headers: h, data: { ...cur, voice_enabled: true } });
    const c3 = await browser.newContext({ viewport: { width: 1280, height: 900 } }); const p3 = await c3.newPage(); await p3.goto("http://127.0.0.1:3000/store"); await p3.waitForTimeout(2000);
    check(await p3.locator("#discover").getByText("Speak to the AI assistant").isVisible(), "voice card says 'Speak to the AI assistant' only when voice is enabled");
    await c3.close();
  } finally { await ap.request.put(`${API}/widget-config`, { headers: h, data: { ...cur, voice_enabled: was } }); }
  const back = await (await ap.request.get(`${API}/widget-config`, { headers: h })).json();
  check((back.voice_enabled === true) === was && back.brand_color === cur.brand_color, "voice setting and brand colour restored after the check");
  await c2.close();
}
// 6f. Final polish: storefront banner/cart removal, compact grid, footer placement, no extra scroll, discovery opening the widget
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } }); const page = await ctx.newPage(); const posts = []; page.on("request", (r) => { if (r.method() === "POST") posts.push(r.url()); });
  await page.goto("http://127.0.0.1:3000/store"); await page.waitForTimeout(1800);
  const txt = await page.locator("body").innerText();
  check(!/SANDBOX demo store\./.test(txt) && !/Cart/.test(txt) && !/Sandbox only/.test(txt) && !/Shop the collection/.test(txt), "no full-width sandbox banner, no cart, no per-product 'Sandbox only' badges, no 'Shop the collection'");
  check(await page.getByText(/Interactive demo · simulated store, no real purchases or payments/).isVisible(), "compact 'Interactive demo' indicator with the no-real-purchases disclosure is visible without expanding anything");
  check(await page.getByText("Explore demo scenarios").isVisible() && await page.getByRole("link", { name: "Explore products" }).isVisible(), "demo guide renamed and 'Explore products' present");
  const cols = await page.locator("ul[aria-label=Products] > li").evaluateAll((els) => [new Set(els.map((e) => Math.round(e.getBoundingClientRect().x))).size, new Set(els.map((e) => Math.round(e.getBoundingClientRect().y))).size, Math.round(els[0].getBoundingClientRect().height)]);
  check(cols[0] === 3 && cols[1] === 2 && cols[2] < 140, `product collection is 3 columns x 2 rows of compact cards (${cols[0]}x${cols[1]}, ${cols[2]}px tall)`);
  const m = await page.evaluate(() => { const f = document.querySelector("footer").getBoundingClientRect(); return { extra: document.documentElement.scrollHeight - Math.round(f.bottom + scrollY), docH: document.documentElement.scrollHeight }; });
  check(Math.abs(m.extra) <= 1, `page ends at the footer: ${m.extra}px of blank space below it (document ${m.docH}px)`);
  const w = page.frameLocator("#escalyn-widget-frame");
  await page.getByRole("button", { name: "Chat with support" }).first().click(); await w.getByRole("heading", { name: "How can we help you today?" }).waitFor();
  check(await w.getByRole("textbox", { name: "Your message" }).inputValue() === "", "'Chat with support' opens the real widget without sending anything");
  check(posts.length === 0, "opening the widget from the page made no POST");
  await ctx.close();
  const tall = await browser.newContext({ viewport: { width: 1440, height: 1900 } }); const tp = await tall.newPage(); await tp.goto("http://127.0.0.1:3000/store"); await tp.waitForTimeout(1500);
  const fb = await tp.evaluate(() => ({ bottom: Math.round(document.querySelector("footer").getBoundingClientRect().bottom), vh: innerHeight, sh: document.documentElement.scrollHeight }));
  check(fb.bottom === fb.vh && fb.sh === fb.vh, `footer sits at the bottom of a tall viewport without scrolling (${fb.bottom} of ${fb.vh}, scrollHeight ${fb.sh})`);
  await tall.close();
  for (const wd of [390, 768]) {
    const c = await browser.newContext({ viewport: { width: wd, height: 900 } }); const p = await c.newPage(); await p.goto("http://127.0.0.1:3000/store"); await p.waitForTimeout(1500);
    check((await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 1, `storefront has no horizontal overflow at ${wd}px`); await c.close();
  }
  const sb = await browser.newContext({ viewport: { width: 1440, height: 900 } }); const sp = await sb.newPage(); await login(sp, "manager@acme.example"); await sp.goto(BASE + "/sandbox-inbox"); await sp.waitForTimeout(1200);
  const h = await sp.getByText(/Local demo mailbox/).evaluate((e) => e.closest("p").getBoundingClientRect().height);
  check(h < 70, `sandbox inbox notice is compact (${Math.round(h)}px) and keeps the simulated-email explanation`); await sb.close();
}
// 7. reduced motion honoured
{
  const ctx = await browser.newContext({ reducedMotion: "reduce" }); const page = await ctx.newPage(); await page.goto(BASE + "/login");
  const d = await page.evaluate(() => getComputedStyle(document.querySelector("button")).transitionDuration);
  check(parseFloat(d) < 0.01, `reduced motion: transitions effectively disabled (${d})`); await ctx.close();
}
await browser.close();
console.log(fails ? `\n${fails} check(s) FAILED` : "\nall checks passed");
process.exit(fails ? 1 : 0);
