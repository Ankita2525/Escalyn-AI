import type { Metadata } from "next";
import { StoreDemo } from "./store-demo";

export const metadata: Metadata = { title: "Acme Store (sandbox demo)" };

export default function StorePage() {
  return <StoreDemo />;
}
