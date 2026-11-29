"use client";

import { useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { PageHeader, Pill } from "@/components/ui";
import { WidgetPreview } from "@/components/widget-preview";
import { api } from "@/lib/api";
import { installSnippet, parseOrigins, type WidgetSettings } from "@/lib/support";
import { useWorkspace } from "@/lib/workspace";

export default function Customization() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [form, setForm] = useState<WidgetSettings | null>(null);
  const [origins, setOrigins] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [host, setHost] = useState("");
  const [saved, setSaved] = useState<WidgetSettings | null>(null);
  const [copied, setCopied] = useState(false);
  const isAdmin = membership.role === "admin";

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setHost(window.location.origin);
    api<WidgetSettings>("/widget-config", { token, tenantId })
      .then((value) => {
        setForm(value);
        setSaved(value);
        setOrigins(value.allowed_origins.join("\n"));
      })
      .catch((e: Error) => setError(e.message));
  }, [token, tenantId]);

  if (!form) {
    return error
      ? <p role="alert" className="error">{error}</p>
      : <p className="text-sm text-slate-600">Loading…</p>;
  }
  const set = <K extends keyof WidgetSettings>(key: K, value: WidgetSettings[K]) =>
    setForm({ ...form, [key]: value });

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    setMessage("");
    const { widget_public_key: _, ...body } = form!;
    void _;
    try {
      const saved = await api<WidgetSettings>("/widget-config", {
        method: "PUT", token, tenantId,
        body: { ...body, allowed_origins: parseOrigins(origins) },
      });
      setForm(saved);
      setSaved(saved);
      setOrigins(saved.allowed_origins.join("\n"));
      setMessage("Saved. Reload the page that embeds the widget to see the change.");
    } catch (e) {
      setError(`${(e as Error).message}. Origins must look like https://shop.example.com.`);
    }
    setBusy(false);
  }

  const dirty = saved !== null && JSON.stringify([form.display_name, form.welcome_message, form.brand_color, form.position, form.logo_text, form.voice_enabled === true, parseOrigins(origins)])
    !== JSON.stringify([saved.display_name, saved.welcome_message, saved.brand_color, saved.position, saved.logo_text, saved.voice_enabled === true, saved.allowed_origins]);
  const isAcme = membership.tenant_slug === "acme";
  const chatUrl = `/widget/${form.widget_public_key}`;

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader eyebrow="Administration · Customer experience" title="Chat widget"
        actions={<>
          {isAcme && <a className="btn-secondary inline-flex items-center gap-1.5" href="http://127.0.0.1:3000/store" target="_blank" rel="noopener noreferrer"><Icon name="store" />Open customer storefront</a>}
          <a className="btn inline-flex items-center gap-1.5" href={chatUrl} target="_blank" rel="noopener noreferrer"><Icon name="send" />Open actual customer chat</a>
        </>}>
        Configure what customers see, and check it against a live picture of the widget. The chat link opens this organization&apos;s own widget
        (key <code>{form.widget_public_key}</code>) in a new tab; the storefront link appears only for the Acme demo organization.
      </PageHeader>
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]">
      <div className="min-w-0 space-y-4">
      <form onSubmit={save} className="card space-y-3 text-sm">
        <h2 className="font-display text-xl">Widget configuration</h2>
        <fieldset disabled={!isAdmin || busy} className="space-y-3">
          <label className="block">Business name
            <input className="input mt-1" required maxLength={60} value={form.display_name}
              onChange={(e) => set("display_name", e.target.value)} />
          </label>
          <label className="block">Welcome message
            <textarea className="input mt-1" required rows={2} maxLength={300}
              value={form.welcome_message}
              onChange={(e) => set("welcome_message", e.target.value)} />
          </label>
          <div className="flex flex-wrap gap-4">
            <label>Brand colour
              <input type="color" className="mt-1 block h-10 w-16" value={form.brand_color}
                onChange={(e) => set("brand_color", e.target.value)} />
            </label>
            <label>Position
              <select className="input mt-1 w-40" value={form.position}
                onChange={(e) => set("position", e.target.value as "left" | "right")}>
                <option value="right">Bottom right</option>
                <option value="left">Bottom left</option>
              </select>
            </label>
            <label>Logo initials (up to 3)
              <input className="input mt-1 w-32" maxLength={3} value={form.logo_text}
                onChange={(e) => set("logo_text", e.target.value)} />
            </label>
          </div>
          <label className="block">Websites allowed to embed the widget (one origin per line)
            <textarea className="input mt-1 font-mono" rows={3} value={origins}
              onChange={(e) => setOrigins(e.target.value)} />
          </label>
          <p className="text-xs text-slate-600">
            This only controls where browsers may show the widget. It is not authentication:
            account data and actions always require a verified customer session.
          </p>
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={form.voice_enabled === true}
              onChange={(e) => set("voice_enabled", e.target.checked)} />
            <span>
              Voice input and read-aloud (push to talk)
              <span className="block text-xs text-slate-600">
                Speech is turned into text on this server (local models, no cloud service);
                recordings are not stored. Customers always review the text before sending,
                and voice never confirms a refund, cancellation or other request. The website
                must also add <code>data-allow-microphone=&quot;true&quot;</code> to the install
                snippet.
              </span>
            </span>
          </label>
          {isAdmin && <button className="btn">Save</button>}
        </fieldset>
        {!isAdmin && <p className="text-slate-600">Only an admin can change these.</p>}
        {message && <p role="status" className="text-green-800">{message}</p>}
        {error && <p role="alert" className="error">{error}</p>}
      </form>
      <section className="card text-sm">
        <div className="flex items-center justify-between gap-2"><h2 className="font-display text-xl">Install</h2>
          <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => { void navigator.clipboard.writeText(installSnippet(host, form.widget_public_key)); setCopied(true); }}>{copied ? "Copied" : "Copy snippet"}</button></div>
        <p className="mt-1">Add this to each page of an allowed website:</p>
        <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-3 text-xs text-slate-100">
          {installSnippet(host, form.widget_public_key)}
        </pre>
        <p className="mt-2 text-xs text-slate-600">
          The widget key is public. This deployment is a local sandbox demo and must not be
          exposed to the internet.
        </p>
      </section>
      </div>
      <aside aria-label="Live preview" className="min-w-0 space-y-3 xl:sticky xl:top-20">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-display text-xl">Live preview</h2>
          <Pill tone={dirty ? "warn" : "good"} icon={dirty ? "alert" : "check"}>{dirty ? "Unsaved changes" : "Matches saved settings"}</Pill>
        </div>
        <WidgetPreview name={form.display_name} welcome={form.welcome_message} color={form.brand_color} logo={form.logo_text} position={form.position} voice={form.voice_enabled === true} />
        <p className="text-xs text-slate-600">{dirty ? "This preview shows your unsaved edits. Customers still see the last saved settings until you press Save." : "Customers currently see these saved settings."} The preview creates no
          customer session, sends no message and calls no model.</p>
      </aside>
      </div>
    </div>
  );
}
