"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { LiveStatus, Notifications } from "@/components/notifications";
import { api } from "@/lib/api";
import { BrandMark } from "@/components/brand";
import { ThemeControl } from "@/components/theme-control";
import { NAV, NAV_GROUPS, pageGroup, pageLabel } from "@/lib/nav";
import { LiveProvider, useLiveData } from "@/lib/live";
import { useWorkspace, WorkspaceProvider } from "@/lib/workspace";


function PendingCount() {
  const { token, membership } = useWorkspace();
  const tenantId = membership.tenant_id;
  const [pending, setPending] = useState(0);
  useLiveData(
    useCallback(
      async () =>
        setPending(
          (await api<{ pending: number }>("/approvals/count", { token, tenantId })).pending,
        ),
      [token, tenantId],
    ),
    (e) => e.type === "action.updated",
  );
  return pending ? (
    <span className="rounded-full bg-amber-200 px-2 text-xs font-semibold text-amber-950">
      {pending}<span className="sr-only"> pending</span>
    </span>
  ) : null;
}

const initials = (name: string) =>
  name.split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("") || "?";

function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const { me, membership, switchTenant, signOut, token } = useWorkspace();
  const [menuOpen, setMenuOpen] = useState(false);
  const [widgetKey, setWidgetKey] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api<{ widget_public_key: string }>("/tenant", { token, tenantId: membership.tenant_id })
      .then((t) => { if (live) setWidgetKey(t.widget_public_key); }).catch(() => { if (live) setWidgetKey(null); });
    return () => { live = false; };
  }, [token, membership.tenant_id]);
  const page = pageLabel(path);
  const group = pageGroup(path);
  useEffect(() => {
    // A small-screen menu closes after navigation.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setMenuOpen(false);
  }, [path]);
  const visible = NAV.filter((item) => !item.roles || item.roles.includes(membership.role));
  return (
    <div className="flex min-h-screen">
      <a href="#main" className="skip-link">Skip to content</a>
      {menuOpen && <div className="fixed inset-0 z-30 bg-black/50 md:hidden" aria-hidden="true" onClick={() => setMenuOpen(false)} />}
      <aside id="dashboard-menu" aria-label="Sidebar"
        className={`${menuOpen ? "fixed inset-y-0 left-0 z-40 flex" : "hidden md:flex"} h-screen w-72 shrink-0 flex-col gap-4 overflow-y-auto border-r border-slate-200 p-4 md:sticky md:top-0 md:w-64`}
        style={{ background: "var(--sidebar)" }}>
        <div className="flex items-center justify-between">
          <Link href="/overview" aria-label="Escalyn AI home" className="inline-flex items-center gap-2 rounded-lg px-1">
            <BrandMark className="h-7 w-7" />
            <span className="font-display text-xl">Escalyn</span>
          </Link>
          <button type="button" className="rounded-lg p-1.5 hover:bg-slate-100 md:hidden" aria-label="Close menu"
            onClick={() => setMenuOpen(false)}><Icon name="x" className="h-5 w-5" /></button>
        </div>
        <label className="relative flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-2.5 text-xs text-slate-600 focus-within:outline focus-within:outline-2 focus-within:outline-offset-2"
          style={{ outlineColor: "var(--focus)" }}>
          <span aria-hidden="true" className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-indigo-50 font-display text-base font-semibold text-indigo-700"
            style={{ border: "1px solid var(--accent-line)" }}>{initials(membership.tenant_name)}</span>
          <span className="min-w-0 flex-1">
            Organization
            <select className="block w-full appearance-none truncate bg-transparent pr-5 text-sm font-semibold text-slate-900 focus:outline-none"
              value={membership.tenant_id} onChange={(e) => switchTenant(e.target.value)}>
              {me.memberships.map((m) => (
                <option key={m.tenant_id} value={m.tenant_id}>{m.tenant_name}</option>
              ))}
            </select>
          </span>
          <Icon name="chevd" className="pointer-events-none absolute right-3 h-4 w-4 text-slate-500" />
        </label>
        <nav aria-label="Main" className="flex-1 text-sm">
          {NAV_GROUPS.map((g) => {
            const items = visible.filter((i) => i.group === g);
            return items.length === 0 ? null : (
              <div key={g} role="group" aria-labelledby={`nav-${g.replaceAll(" ", "-")}`} className="mt-5 first:mt-0">
                <p id={`nav-${g.replaceAll(" ", "-")}`}
                  className="px-2.5 pb-1.5 text-[11px] font-bold uppercase tracking-[.12em] text-slate-600">{g}</p>
                <div className="space-y-0.5">
                  {items.map((item) => (
                    <Link key={item.href} href={item.href}
                      aria-current={path === item.href ? "page" : undefined}
                      className="group relative flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-slate-700 hover:bg-slate-100 aria-[current=page]:bg-indigo-50 aria-[current=page]:font-semibold aria-[current=page]:text-slate-900">
                      <span aria-hidden="true" className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-transparent group-aria-[current=page]:bg-indigo-700" />
                      <Icon name={item.icon} className="h-[18px] w-[18px] text-slate-500 group-aria-[current=page]:text-indigo-700" />
                      <span className="flex-1">{item.label}</span>
                      {item.href === "/approvals" && <PendingCount />}
                    </Link>
                  ))}
                </div>
              </div>
            );
          })}
        </nav>
        <div role="group" aria-labelledby="nav-cx" className="text-sm">
          <p id="nav-cx" className="px-2.5 pb-1.5 text-[11px] font-bold uppercase tracking-[.12em] text-slate-600">Customer experience</p>
          <div className="space-y-0.5">
            {membership.tenant_slug === "acme" && (
              <a href="http://127.0.0.1:3000/store" target="_blank" rel="noopener noreferrer" className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-slate-700 hover:bg-slate-100">
                <Icon name="store" className="h-[18px] w-[18px] text-slate-500" /><span className="flex-1">Demo storefront<span className="sr-only"> (opens in a new tab)</span></span><Icon name="chevr" className="h-3 w-3 text-slate-500" />
              </a>
            )}
            {widgetKey && (
              <a href={`/widget/${widgetKey}`} target="_blank" rel="noopener noreferrer" className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-slate-700 hover:bg-slate-100">
                <Icon name="send" className="h-[18px] w-[18px] text-slate-500" /><span className="flex-1">Customer chat preview<span className="sr-only"> (opens in a new tab)</span></span><Icon name="chevr" className="h-3 w-3 text-slate-500" />
              </a>
            )}
            <Link href="/" className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-slate-700 hover:bg-slate-100">
              <Icon name="home" className="h-[18px] w-[18px] text-slate-500" /><span className="flex-1">Public landing page</span>
            </Link>
          </div>
        </div>
        <div className="space-y-3">
          <p className="rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-2 text-xs text-amber-900">
            <strong className="tracking-wide">SANDBOX DEMO</strong>
            <span className="block">No real orders, payments or emails.</span>
          </p>
          <div className="flex items-center gap-2.5 rounded-xl border border-slate-200 bg-white p-2.5">
            <span aria-hidden="true" className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-indigo-50 text-xs font-bold text-indigo-700"
              style={{ border: "1px solid var(--accent-line)" }}>{initials(me.name || me.email)}</span>
            <span className="min-w-0 flex-1 text-xs">
              <span className="block truncate font-semibold text-slate-900">{me.name || me.email}</span>
              <span className="block truncate text-slate-600">{me.email} · {membership.role}</span>
            </span>
            <button type="button" className="rounded-lg px-2 py-1 text-xs font-semibold text-indigo-700 hover:bg-slate-100" onClick={signOut}>
              Sign out
            </button>
          </div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-slate-200 px-4 backdrop-blur md:px-8"
          style={{ background: "color-mix(in srgb, var(--bg) 88%, transparent)" }}>
          <button type="button" className="btn-secondary !px-2.5 !py-1.5 md:hidden" aria-expanded={menuOpen}
            aria-controls="dashboard-menu" onClick={() => setMenuOpen((open) => !open)}>
            <Icon name="menu" className="mr-1.5 inline h-4 w-4" />Menu
          </button>
          <nav aria-label="Breadcrumb" className="min-w-0 flex-1 truncate text-sm text-slate-600">
            <ol className="flex items-center gap-1.5">
              <li className="hidden truncate sm:block">{membership.tenant_name}</li>
              {group && <li className="hidden items-center gap-1.5 sm:flex"><Icon name="chevr" className="h-3 w-3" />{group}</li>}
              {page && <li aria-current="page" className="flex items-center gap-1.5 truncate font-semibold text-slate-900"><Icon name="chevr" className="hidden h-3 w-3 sm:block" />{page}</li>}
            </ol>
          </nav>
          <LiveStatus />
          <Notifications />
          <div className="hidden lg:block"><ThemeControl /></div>
        </header>
        {/* key remounts pages on org switch so one tenant's data never lingers on screen */}
        <main id="main" key={membership.tenant_id} className="min-w-0 flex-1 p-4 md:p-8">
          <div className="mb-5 lg:hidden"><ThemeControl /></div>
          {children}
        </main>
      </div>
    </div>
  );
}

function Connected({ children }: { children: React.ReactNode }) {
  const { token, membership } = useWorkspace();
  return (
    <LiveProvider key={membership.tenant_id} token={token} tenantId={membership.tenant_id}>
      <Shell>{children}</Shell>
    </LiveProvider>
  );
}

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return (
    <WorkspaceProvider>
      <Connected>{children}</Connected>
    </WorkspaceProvider>
  );
}
