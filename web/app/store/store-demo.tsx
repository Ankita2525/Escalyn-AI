"use client";

import { useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { ART } from "./art";

const STORE_ORIGIN = "http://127.0.0.1:3000";
const WIDGET_ORIGIN = "http://localhost:3000";

// Names and prices are the sandbox catalogue's own (backend/sandbox/seed.py).
const PRODUCTS = [
  { sku: "MUG-01", name: "Ceramic Mug", price: "$24", tag: "Desk", blurb: "Stoneware, 12 oz, dishwasher safe." },
  { sku: "LAMP-01", name: "Desk Lamp", price: "$45", tag: "Lighting", blurb: "Adjustable arm, warm light." },
  { sku: "KEYB-01", name: "Mechanical Keyboard", price: "$89", tag: "Desk", blurb: "Tactile switches, compact layout." },
  { sku: "DESK-01", name: "Standing Desk", price: "$249", tag: "Furniture", blurb: "Sit-stand frame, solid top." },
  { sku: "CHAIR-01", name: "Office Chair", price: "$129", tag: "Furniture", blurb: "Mesh back, adjustable height." },
  { sku: "BAG-01", name: "Laptop Bag", price: "$59", tag: "Carry", blurb: "Padded sleeve, water-resistant." },
];
const TAGS = ["All", "Desk", "Lighting", "Furniture", "Carry"];
const SCRIPTS = [
  ["Policy question", "What is the return window?"],
  ["Track an order (verify first)", "Where is my order #A-1003?"],
  ["Small refund", "The ceramic mug on order #A-1001 arrived damaged, please refund it"],
  ["Refund that needs a manager", "The standing desk on order #A-1005 arrived damaged, please refund it"],
  ["Cancel an order", "Please cancel my order #A-1002"],
  ["Reach a person", "I want to talk to a human"],
];

// Acme's storefront accent follows the approved Champagne Gold direction; the product artwork keeps its own warm palette. Scoped to this page.
const STYLE = `
.acme{--shop:#8A642A;--fill:#D3B477;--fill-ink:#1A1408;--ill-1:#C9AE7B;--ill-2:#E4DAC4;--ill-3:#F0EBDF;--ill-4:#3B3A37;--ill-5:#7F8B72;--ill-6:#9A9183}
[data-theme="dark"] .acme{--shop:#D3B477;--fill:#D3B477;--fill-ink:#1A1408;--ill-1:#D3B477;--ill-2:#8E8672;--ill-3:#262725;--ill-4:#E6E0D2;--ill-5:#8DA27E;--ill-6:#7C766A}
.acme .shop-btn{background:var(--fill);color:var(--fill-ink);border-radius:999px;padding:.6rem 1.2rem;font-weight:600;font-size:.9rem;display:inline-block}
.acme .shop-btn.o{background:transparent;color:var(--text);border:1px solid var(--line-strong)}
`;

function Art({ sku, name }: { sku: string; name: string }) {
  return (
    <svg viewBox="0 0 276 200" role="img" aria-label={`Illustration of the ${name}`} className="relative h-[78%] w-[78%]"
      style={{ filter: "drop-shadow(0 10px 8px rgba(40,24,12,.18))" }}>
      <ellipse cx="138" cy="186" rx="88" ry="7" fill="var(--ill-4)" opacity=".12" />
      {ART[sku]}
    </svg>
  );
}

/** A stand-in for a customer's website. It knows only the public widget key. */
export function StoreDemo() {
  const [origin, setOrigin] = useState("");
  const [tag, setTag] = useState("All");
  const [note, setNote] = useState("");
  const [voice, setVoice] = useState<boolean | null>(null); // reported by the widget itself: null until it has loaded
  const ask = (scenario: string) => {
    if (scenario === "voice" && voice === false) {
      setNote("Voice support isn't enabled for this business, so there is nothing to try yet. An administrator can turn it on under Administration → Chat widget; you can still type to the assistant.");
      return;
    }
    // Opens the real widget and prepares a starting point. It never sends, verifies, records or acts.
    const w = (window as unknown as { EscalynWidget?: { prepare: (s: string) => void } }).EscalynWidget;
    if (!w) { setNote(`The support widget loads only when this page is opened at ${STORE_ORIGIN}/store.`); return; }
    setNote(""); w.prepare(scenario);
  };
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOrigin(window.location.origin);
    if (window.location.origin !== STORE_ORIGIN) return;
    const onState = (e: Event) => setVoice((e as CustomEvent<{ voice?: boolean }>).detail?.voice === true);
    window.addEventListener("escalyn:state", onState);
    const known = (window as unknown as { EscalynWidget?: { voice?: boolean } }).EscalynWidget?.voice;
    if (typeof known === "boolean") setVoice(known);
    const script = document.createElement("script");
    script.src = `${WIDGET_ORIGIN}/embed.js`;
    script.dataset.widgetKey = "wk_demo_acme";
    script.dataset.allowMicrophone = "true"; // this demo shop opts in to voice
    script.async = true;
    document.body.appendChild(script);
    return () => {
      window.removeEventListener("escalyn:state", onState);
      script.remove();
      document.getElementById("escalyn-widget-frame")?.remove();
    };
  }, []);
  const shown = PRODUCTS.filter((p) => tag === "All" || p.tag === tag);

  return (
    <div className="acme flex min-h-screen flex-col" style={{ background: "var(--bg)", color: "var(--text)" }}>
      <style>{STYLE}</style>
      <header className="border-b" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <a href="#top" className="flex items-center gap-2.5" aria-label="Acme Store home">
            <span aria-hidden="true" className="grid h-9 w-9 place-items-center rounded-lg font-display text-lg" style={{ background: "var(--fill)", color: "var(--fill-ink)" }}>A</span>
            <span className="font-display text-2xl">Acme Store</span>
          </a>
          <span className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold" style={{ borderColor: "var(--accent-line)", background: "var(--accent-soft)", color: "var(--shop)" }}>
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full" style={{ background: "var(--fill)" }} />Interactive demo · simulated store, no real purchases or payments
          </span>
          <nav aria-label="Store" className="ml-auto flex flex-wrap items-center gap-5 text-sm font-medium">
            <a href="#discover">Customer support</a><a href="#shop">Products</a><a href="#policies">Returns</a>
            <button type="button" onClick={() => ask("welcome")} className="rounded-full border px-3.5 py-1.5 font-semibold" style={{ borderColor: "var(--accent-line)", color: "var(--shop)" }}>Chat with support</button>
          </nav>
        </div>
      </header>

      <main id="top" className="flex-1">
        <section className="mx-auto grid max-w-6xl items-center gap-8 px-4 py-8 md:grid-cols-[1.2fr_1fr] md:py-10">
          <div>
            <p className="text-xs font-bold uppercase tracking-[.16em]" style={{ color: "var(--shop)" }}>A demo of AI customer support</p>
            <h1 className="mt-2" style={{ fontFamily: "var(--font-display)", fontWeight: 500, fontSize: "clamp(2.3rem, 4.8vw, 3.4rem)", lineHeight: 1.06 }}>
              Desk gear, <em style={{ color: "var(--shop)" }}>demonstrated.</em>
            </h1>
            <p className="mt-3 max-w-lg text-lg" style={{ color: "var(--text-muted)" }}>
              Acme Store is a fictional shop. Use it to see how a business supports its customers with Escalyn AI: ask about returns, track an order,
              request a refund, speak to the assistant, or reach a person.
            </p>
            <div className="mt-5 flex flex-wrap gap-3"><button type="button" className="shop-btn" onClick={() => ask("welcome")}>Start exploring customer support</button><a className="shop-btn o" href="#shop">Explore products</a></div>
          </div>
          <svg viewBox="0 0 520 380" aria-hidden="true" className="hidden max-h-60 w-full rounded-2xl md:block" style={{ background: "var(--bg-sunken)" }}>
            <rect x="330" y="40" width="130" height="150" rx="10" fill="none" stroke="var(--line-strong)" strokeWidth="3" /><path d="M395 40v150M330 115h130" stroke="var(--line-strong)" strokeWidth="3" />
            <rect x="40" y="262" width="440" height="22" rx="8" fill="var(--ill-4)" /><rect x="70" y="284" width="16" height="72" rx="4" fill="var(--ill-4)" /><rect x="434" y="284" width="16" height="72" rx="4" fill="var(--ill-4)" />
            <rect x="150" y="150" width="190" height="110" rx="10" fill="var(--surface)" stroke="var(--ill-4)" strokeWidth="5" /><rect x="164" y="164" width="162" height="82" rx="4" fill="var(--ill-3)" /><path d="M178 226l30-34 26 22 24-30 40 42z" fill="var(--ill-2)" />
            <path d="M92 262v-96l44-30" stroke="var(--ill-1)" strokeWidth="7" fill="none" strokeLinecap="round" strokeLinejoin="round" /><path d="M112 118l44 22 14-26-44-22z" fill="var(--ill-1)" />
            <rect x="372" y="222" width="42" height="40" rx="10" fill="var(--ill-6)" /><path d="M414 232a14 14 0 0 1 0 22" stroke="var(--ill-6)" strokeWidth="6" fill="none" />
            <path d="M450 262c-10-28 0-52 12-70 10 24 6 48-12 70zM450 262c-18-18-30-30-30-52 18 8 30 28 30 52z" fill="var(--ill-5)" /><rect x="436" y="248" width="30" height="14" rx="3" fill="var(--ill-6)" />
          </svg>
        </section>

        {origin && origin !== STORE_ORIGIN && (
          <p className="mx-auto mb-4 max-w-6xl rounded-lg border p-3 text-sm" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
            To see the chat widget, open this page at{" "}
            <a className="underline" href={`${STORE_ORIGIN}/store`}>{STORE_ORIGIN}/store</a>.
            That makes the store a different website from the widget, as it would be for a real
            customer, and it is the one origin this demo tenant allows.
          </p>
        )}

        <section id="discover" aria-labelledby="disc-h" className="mx-auto max-w-6xl px-4 pb-8">
          <div className="rounded-3xl border p-6 md:p-7" style={{ background: "var(--surface)", borderColor: "var(--line)" }}>
            <p className="text-xs font-bold uppercase tracking-[.14em]" style={{ color: "var(--shop)" }}>Powered by Escalyn AI</p>
            <h2 id="disc-h" className="mt-1.5 text-3xl md:text-4xl" style={{ fontFamily: "var(--font-display)", fontWeight: 500 }}>Experience intelligent customer support.</h2>
            <p className="mt-2 max-w-2xl" style={{ color: "var(--text-muted)" }}>Explore how an AI assistant can answer questions, manage orders and connect you with a real support specialist.</p>
            <ul className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {[["track", "package", "Track an order", "Check your delivery status"], ["refund", "refresh", "Request a refund", "Experience a secure action"],
                ["voice", "mic", "Try voice support", voice === false ? "Not enabled for this business" : voice === null ? "Checking availability…" : "Speak to the AI assistant"], ["human", "headset", "Talk to a person", "Experience live human handoff"]].map(([id, icon, t, d]) => (
                <li key={id}><button type="button" onClick={() => ask(id)} aria-disabled={id === "voice" && voice === false ? true : undefined} className="flex h-full w-full flex-col gap-1.5 rounded-2xl border p-4 text-left transition hover:border-[var(--accent-line)] aria-disabled:opacity-60" style={{ borderColor: "var(--line)", background: "var(--bg)" }}>
                  <span style={{ color: "var(--shop)" }}><Icon name={icon} className="h-5 w-5" /></span><span className="text-base font-semibold">{t}</span><span className="text-sm" style={{ color: "var(--text-muted)" }}>{d}</span></button></li>
              ))}
            </ul>
            <button type="button" onClick={() => ask("welcome")} className="mt-4 w-full rounded-full px-6 py-3 text-base font-semibold" style={{ background: "var(--fill)", color: "var(--fill-ink)" }}>Start exploring customer support</button>
            <p className="mt-2.5 text-center text-sm" style={{ color: "var(--text-muted)" }}>Interactive sandbox · No real payments or transactions</p>
            {note && <p role="status" className="mt-2 text-center text-sm" style={{ color: "var(--amber-text)" }}>{note}</p>}
          </div>
        </section>

        <section id="shop" aria-labelledby="shop-h" className="mx-auto max-w-6xl px-4 pb-8">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div><h2 id="shop-h" className="font-display text-2xl">Products</h2>
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>Sample products used in the support scenarios. Nothing here can be purchased.</p></div>
            <div role="group" aria-label="Categories" className="flex flex-wrap gap-1.5">
              {TAGS.map((t) => (
                <button key={t} type="button" aria-pressed={tag === t} onClick={() => setTag(t)}
                  className="rounded-full border px-3 py-1 text-sm font-medium aria-pressed:border-transparent aria-pressed:bg-[var(--fill)] aria-pressed:text-[var(--fill-ink)]"
                  style={{ borderColor: "var(--line)", color: tag === t ? "var(--fill-ink)" : "var(--text-muted)" }}>{t}</button>
              ))}
            </div>
          </div>
          <ul aria-label="Products" className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {shown.map((p) => (
              <li key={p.sku} className="flex items-center gap-4 rounded-2xl border p-3 transition hover:border-[var(--accent-line)]" style={{ background: "var(--surface)", borderColor: "var(--line)" }}>
                <div className="grid h-24 w-24 shrink-0 place-items-center rounded-xl" style={{ background: "var(--bg-sunken)" }}><Art sku={p.sku} name={p.name} /></div>
                <div className="min-w-0 flex-1">
                  <p className="text-[11px] font-bold uppercase tracking-wider" style={{ color: "var(--shop)" }}>{p.tag}</p>
                  <h3 className="font-display text-lg leading-tight">{p.name}</h3>
                  <p className="truncate text-sm" style={{ color: "var(--text-muted)" }}>{p.blurb}</p>
                  <p className="mt-1 font-semibold">{p.price}</p>
                </div>
              </li>
            ))}
          </ul>
        </section>

        <section id="policies" aria-labelledby="pol-h" className="mx-auto max-w-6xl px-4 pb-8">
          <h2 id="pol-h" className="font-display text-2xl">Returns and support</h2>
          <ul className="mt-3 grid divide-y rounded-2xl border md:grid-cols-3 md:divide-x md:divide-y-0" style={{ borderColor: "var(--line)", background: "var(--surface)" }}>
            {[["clock", "30-day returns", "Returns are accepted within 30 days of delivery."], ["package", "Damaged items", "Report damage within 7 days of delivery. In this demo no photo is collected or checked."], ["shield", "Refunds above $100", "Reviewed and approved by a manager before anything happens."]].map(([icon, h, t]) => (
              <li key={h} className="flex gap-3 p-4" style={{ borderColor: "var(--line)" }}><span style={{ color: "var(--shop)" }}><Icon name={icon} className="mt-0.5 h-5 w-5" /></span>
                <span><span className="block font-semibold">{h}</span><span className="block text-sm" style={{ color: "var(--text-muted)" }}>{t}</span></span></li>
            ))}
          </ul>
          <div id="support" className="mt-4 rounded-2xl border p-5" style={{ background: "var(--surface)", borderColor: "var(--line)" }}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div><h3 className="font-display text-xl">Need a hand?</h3>
                <p className="text-sm" style={{ color: "var(--text-muted)" }}>Ask about returns, track an order, or reach a person. Answers come from the shop&apos;s help articles with their sources.</p></div>
              <button type="button" className="shop-btn" onClick={() => ask("welcome")}>Chat with support</button>
            </div>
            <details className="mt-3 text-sm">
              <summary className="cursor-pointer font-semibold">Explore demo scenarios</summary>
              <p className="mt-2">Demo shopper: <strong>alice@example.com</strong>. Account questions need verification. No email is sent: a staff admin or manager reads the code in the dashboard under <em>Sandbox inbox</em>.</p>
              <dl className="mt-2 space-y-2">
                {SCRIPTS.map(([label, text]) => (
                  <div key={label}><dt className="font-medium">{label}</dt>
                    <dd className="select-all rounded px-2 py-1" style={{ background: "var(--bg-sunken)" }}>{text}</dd></div>
                ))}
              </dl>
            </details>
          </div>
        </section>
      </main>

      <footer className="border-t py-5 text-sm" style={{ borderColor: "var(--line)", background: "var(--surface)", color: "var(--text-muted)" }}>
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4">
          <p><strong className="font-display text-lg" style={{ color: "var(--text)" }}>Acme Store</strong> · A fictional shop for demonstrating Escalyn AI. Illustrations are original artwork.</p>
          <p>Interactive demo: products, orders, payments and emails are simulated. Support is the embedded Escalyn assistant.</p>
        </div>
      </footer>
    </div>
  );
}
