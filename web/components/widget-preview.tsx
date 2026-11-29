import { Icon } from "@/components/icons";
import { safeBrand, textOn } from "@/lib/widget";

/** A static picture of the customer widget for the admin page, drawn from the form values only:
 * no session, no API call, no model, no action. It mirrors components/widget/widget-app.tsx. */
export function WidgetPreview({ name, welcome, color, logo, position, voice }: {
  name: string; welcome: string; color: string; logo: string; position: "left" | "right"; voice: boolean;
}) {
  color = safeBrand(color);
  const ink = textOn(color);
  const mark = { background: color, color: ink };
  const side = position === "left" ? "items-start" : "items-end";
  return (
    <div className="rounded-2xl border p-4" style={{ background: "var(--bg-sunken)", borderColor: "var(--line)" }}>
      <div className={`flex flex-col gap-3 ${side}`}>
        <div role="img" aria-label={`Preview of the chat window for ${name}`} className="w-full max-w-[22rem] overflow-hidden rounded-[1.5rem] border shadow-xl"
          style={{ background: "var(--surface)", borderColor: "var(--line-strong)" }}>
          <div className="flex items-center gap-3 border-b px-4 py-3" style={{ background: "var(--surface-raised)", borderColor: "var(--line)" }}>
            <span className="grid h-10 w-10 place-items-center rounded-full" style={mark}><Icon name="headset" className="h-5 w-5" /></span>
            <div className="min-w-0 flex-1"><p className="truncate text-base font-semibold" style={{ fontFamily: "var(--font-display)" }}>{name || "Your business"}</p>
              <p className="flex items-center gap-1.5 text-xs" style={{ color: "var(--text-muted)" }}><span className="inline-block h-2 w-2 rounded-full" style={{ background: "var(--jade)" }} />AI-powered assistance</p></div>
            <Icon name="minus" className="h-4 w-4" /><Icon name="x" className="h-4 w-4" />
          </div>
          <div className="space-y-3 p-4">
            <p className="text-[11px] font-bold uppercase tracking-[.14em]" style={{ color: "var(--text-muted)" }}>Welcome to {(name || "your business").split(" ")[0]}</p>
            <p className="text-2xl font-semibold leading-tight" style={{ fontFamily: "var(--font-display)" }}>How can we help you today?</p>
            <p className="text-sm" style={{ color: "var(--text-muted)" }}>{welcome || "Welcome message"}</p>
            {[["package", "Track my order"], ["refresh", "Returns & refunds"], ["book", "Store policies"], ["headset", "Talk to our team"]].map(([i, t]) => (
              <div key={t} className="flex items-center gap-3 rounded-xl border px-3 py-2.5 text-sm font-semibold" style={{ borderColor: "var(--line)" }}><Icon name={i} className="h-4 w-4" />{t}</div>
            ))}
          </div>
          <div className="flex items-center gap-2 px-3 pb-2">
            {voice && <span className="grid h-9 w-9 place-items-center rounded-full border" style={{ borderColor: "var(--line-strong)" }}><Icon name="mic" className="h-4 w-4" /></span>}
            <span className="flex-1 rounded-2xl border px-3.5 py-2.5 text-sm" style={{ borderColor: "var(--line-strong)", color: "var(--text-faint)" }}>Type your message…</span>
            <span className="grid h-10 w-10 place-items-center rounded-full" style={mark}><Icon name="send" className="h-4 w-4" /></span>
          </div>
          <p className="pb-3 text-center text-xs" style={{ color: "var(--text-muted)" }}>Powered by Escalyn AI · Sandbox demo</p>
        </div>
        <span className="inline-flex h-14 items-center gap-2 rounded-full pl-4 pr-5 text-[15px] font-semibold shadow-xl" style={mark}><Icon name="chat" className="h-5 w-5" />Need help?</span>
      </div>
    </div>
  );
}
