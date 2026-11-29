"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, type Tenant } from "@/lib/api";
import { session } from "@/lib/session";

export default function Onboarding() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [error, setError] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const tenant = await api<Tenant>("/tenants", {
        method: "POST",
        body: { name, slug },
        token: session.token(),
      });
      session.setTenant(tenant.id);
      router.push("/overview");
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <main className="mx-auto max-w-sm px-6 py-24">
      <form onSubmit={submit} className="card space-y-4">
        <h1 className="text-xl font-semibold">Create your organization</h1>
        <label className="block text-sm font-medium">
          Name
          <input className="input mt-1" required maxLength={120} value={name}
            onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="block text-sm font-medium">
          Slug (lowercase letters, numbers, dashes)
          <input className="input mt-1" required pattern="[a-z0-9][a-z0-9\-]{1,62}" value={slug}
            onChange={(e) => setSlug(e.target.value)} />
        </label>
        {error && <p role="alert" className="error">{error}</p>}
        <button className="btn w-full">Create</button>
      </form>
    </main>
  );
}
