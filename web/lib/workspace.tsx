"use client";

import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";
import { api, ApiError, type Me, type Membership } from "./api";
import { session } from "./session";

type Workspace = {
  me: Me;
  membership: Membership;
  token: string;
  switchTenant: (id: string) => void;
  signOut: () => void;
};

const Context = createContext<Workspace | null>(null);

export function useWorkspace(): Workspace {
  const value = useContext(Context);
  if (!value) throw new Error("useWorkspace must be used inside WorkspaceProvider");
  return value;
}

// This client-side gate is UX only. Every permission is enforced by the API.
export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [tenantId, setTenantId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const token = session.token();
    if (!token) {
      router.replace("/login");
      return;
    }
    api<Me>("/me", { token })
      .then((result) => {
        if (result.memberships.length === 0) return router.replace("/onboarding");
        const saved = session.tenantId();
        const found = result.memberships.find((m) => m.tenant_id === saved);
        setTenantId((found ?? result.memberships[0]).tenant_id);
        setMe(result);
      })
      .catch((e: ApiError) => {
        if (e.status !== 401) return setError(e.message);
        session.clear();
        router.replace("/login");
      });
  }, [router]);

  if (error) return <p role="alert" className="error p-8">{error}</p>;
  const membership = me?.memberships.find((m) => m.tenant_id === tenantId);
  if (!me || !membership) return <p className="p-8 text-sm text-slate-600">Loading…</p>;

  return (
    <Context.Provider
      value={{
        me,
        membership,
        token: session.token()!,
        switchTenant: (id) => {
          session.setTenant(id);
          setTenantId(id);
        },
        signOut: () => {
          session.clear();
          router.replace("/login");
        },
      }}
    >
      {children}
    </Context.Provider>
  );
}
