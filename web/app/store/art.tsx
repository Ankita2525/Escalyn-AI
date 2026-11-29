/* Original product artwork for the Acme sandbox storefront (colours come from the .acme scope). */
import type { ReactNode } from "react";

export const ART: Record<string, ReactNode> = {
  "MUG-01": <><path d="M118 70c-8-14 8-20 0-36M146 70c-8-14 8-20 0-36" stroke="var(--ill-2)" strokeWidth="5" fill="none" strokeLinecap="round"/><rect x="82" y="84" width="104" height="88" rx="18" fill="var(--ill-6)"/><path d="M186 104a28 28 0 0 1 0 48" stroke="var(--ill-6)" strokeWidth="12" fill="none" strokeLinecap="round"/><ellipse cx="134" cy="88" rx="46" ry="9" fill="var(--ill-2)"/><rect x="98" y="118" width="14" height="30" rx="7" fill="var(--ill-3)" opacity=".6"/></>,
  "LAMP-01": <><path d="M106 176h60M136 176v-58l52-44" stroke="var(--ill-4)" strokeWidth="8" fill="none" strokeLinecap="round" strokeLinejoin="round"/><path d="M168 56l44 24-18 26-44-24z" fill="var(--ill-1)"/><path d="M178 106l-30 70h92z" fill="var(--ill-3)" opacity=".7"/><ellipse cx="136" cy="178" rx="40" ry="8" fill="var(--ill-4)"/></>,
  "DESK-01": <><rect x="30" y="86" width="216" height="16" rx="6" fill="var(--ill-2)"/><rect x="58" y="102" width="12" height="76" rx="3" fill="var(--ill-4)"/><rect x="206" y="102" width="12" height="76" rx="3" fill="var(--ill-4)"/><rect x="44" y="174" width="40" height="8" rx="3" fill="var(--ill-4)"/><rect x="192" y="174" width="40" height="8" rx="3" fill="var(--ill-4)"/><rect x="96" y="40" width="84" height="46" rx="5" fill="var(--surface)" stroke="var(--ill-4)" strokeWidth="4"/><rect x="104" y="48" width="68" height="30" fill="var(--ill-3)"/></>,
  "CHAIR-01": <><rect x="96" y="34" width="84" height="74" rx="22" fill="var(--ill-5)"/><rect x="82" y="108" width="112" height="22" rx="10" fill="var(--ill-6)"/><path d="M138 130v28M138 158l-42 20M138 158l42 20M138 158v22" stroke="var(--ill-4)" strokeWidth="7" strokeLinecap="round"/><circle cx="92" cy="182" r="6" fill="var(--ill-4)"/><circle cx="184" cy="182" r="6" fill="var(--ill-4)"/><circle cx="138" cy="186" r="6" fill="var(--ill-4)"/></>,
  "BAG-01": <><path d="M104 70c0-28 68-28 68 0" stroke="var(--ill-4)" strokeWidth="9" fill="none" strokeLinecap="round"/><rect x="62" y="68" width="152" height="108" rx="22" fill="var(--ill-4)"/><path d="M62 98c0 0 40 26 76 26s76-26 76-26v-12a22 22 0 0 0-22-18H84a22 22 0 0 0-22 18z" fill="var(--ill-1)"/><rect x="124" y="112" width="28" height="22" rx="5" fill="var(--ill-2)"/><rect x="132" y="119" width="12" height="8" rx="2" fill="var(--ill-3)"/><rect x="82" y="146" width="112" height="6" rx="3" fill="var(--ill-3)" opacity=".55"/></>,
  "KEYB-01": (
    <>
      <rect x="40" y="86" width="196" height="82" rx="14" fill="var(--ill-4)" />
      {[0, 1, 2].map((r) => [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((c) => (
        <rect key={`${r}-${c}`} x={52 + c * 17.5} y={96 + r * 22} width="14" height="16" rx="3"
          fill={r === 2 && c === 9 ? "var(--ill-5)" : "var(--ill-3)"} />
      )))}
    </>
  ),
};
