import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { WidgetApp } from "@/components/widget/widget-app";
import { fetchWidgetConfig, isWidgetKey } from "@/lib/widget-server";

export const metadata: Metadata = { title: "Support chat", robots: { index: false } };
// Rendered per request so the CSP nonce from proxy.ts applies and config stays current.
export const dynamic = "force-dynamic";

export default async function WidgetPage({ params, searchParams }: {
  params: Promise<{ publicKey: string }>;
  searchParams: Promise<{ parent?: string | string[] }>;
}) {
  const { publicKey } = await params;
  const { parent } = await searchParams;
  const config = isWidgetKey(publicKey) ? await fetchWidgetConfig(publicKey) : null;
  if (!config) notFound();
  return (
    <>
      <style>{"html,body{background:transparent!important;color-scheme:normal!important}"}</style>
      <WidgetApp publicKey={publicKey} config={config}
        parent={typeof parent === "string" ? parent : null} />
    </>
  );
}
