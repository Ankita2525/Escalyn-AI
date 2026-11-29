/* Icon set (original line icons, 24px grid, currentColor). Decorative by default: pair with text.
 * Shapes are data rendered as elements (no raw HTML). */
type Shape = Record<string, string>;
const SHAPES: Record<string, Shape[]> = {
  minus: [{"tag":"path","d":"M5 12h14"}],
  package: [{"tag":"path","d":"M12 3l8 4.5v9L12 21l-8-4.5v-9z"},{"tag":"path","d":"M12 12l8-4.5M12 12v9M12 12L4 7.5"}],
  chat: [{"tag":"path","d":"M20 12a8 8 0 0 1-11.6 7.1L4 20l1-3.6A8 8 0 1 1 20 12z"}],
  headset: [{"tag":"path","d":"M4 14v-2a8 8 0 0 1 16 0v2"},{"tag":"rect","x":"3","y":"13","width":"4","height":"6","rx":"2"},{"tag":"rect","x":"17","y":"13","width":"4","height":"6","rx":"2"},{"tag":"path","d":"M19 19a4 4 0 0 1-4 3h-2"}],
  home: [{"tag": "path", "d": "M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z"}],
  inbox: [{"tag": "path", "d": "M4 13l2-7h12l2 7v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"}, {"tag": "path", "d": "M4 13h4l1 2h6l1-2h4"}],
  shield: [{"tag": "path", "d": "M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"}, {"tag": "path", "d": "M9 12l2 2 4-4"}],
  book: [{"tag": "path", "d": "M5 4h10a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z"}, {"tag": "path", "d": "M5 17a3 3 0 0 1 3-3h10"}],
  search: [{"tag": "circle", "cx": "11", "cy": "11", "r": "7"}, {"tag": "path", "d": "M16.5 16.5L21 21"}],
  globe: [{"tag": "circle", "cx": "12", "cy": "12", "r": "9"}, {"tag": "path", "d": "M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"}],
  flask: [{"tag": "path", "d": "M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3M8 15h8"}],
  route: [{"tag": "circle", "cx": "6", "cy": "5", "r": "2"}, {"tag": "circle", "cx": "18", "cy": "19", "r": "2"}, {"tag": "path", "d": "M8 5h6a4 4 0 0 1 0 8h-4a4 4 0 0 0 0 8h6"}],
  chart: [{"tag": "path", "d": "M4 20V10M10 20V4M16 20v-7M22 20H2"}],
  users: [{"tag": "circle", "cx": "9", "cy": "8", "r": "3"}, {"tag": "path", "d": "M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6M16 5.2a3 3 0 0 1 0 5.6M17 14.3c2.3.7 4 2.9 4 5.7"}],
  mail: [{"tag": "rect", "x": "3", "y": "5", "width": "18", "height": "14", "rx": "2"}, {"tag": "path", "d": "M3 7l9 6 9-6"}],
  plug: [{"tag": "path", "d": "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"}],
  sliders: [{"tag": "path", "d": "M4 7h10M18 7h2M4 17h2M10 17h10"}, {"tag": "circle", "cx": "16", "cy": "7", "r": "2"}, {"tag": "circle", "cx": "8", "cy": "17", "r": "2"}],
  key: [{"tag": "circle", "cx": "8", "cy": "15", "r": "4"}, {"tag": "path", "d": "M11 12l9-9M16 7l3 3M14 9l2 2"}],
  bell: [{"tag": "path", "d": "M6 17v-6a6 6 0 1 1 12 0v6l1.5 2h-15zM10 21h4"}],
  mic: [{"tag": "rect", "x": "9", "y": "3", "width": "6", "height": "11", "rx": "3"}, {"tag": "path", "d": "M5 11a7 7 0 0 0 14 0M12 18v3"}],
  speaker: [{"tag": "path", "d": "M4 9v6h4l5 4V5L8 9z"}, {"tag": "path", "d": "M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"}],
  send: [{"tag": "path", "d": "M21 3L10 14M21 3l-7 18-4-8-8-4z"}],
  lock: [{"tag": "rect", "x": "5", "y": "11", "width": "14", "height": "9", "rx": "2"}, {"tag": "path", "d": "M8 11V8a4 4 0 0 1 8 0v3"}],
  sparkle: [{"tag": "path", "d": "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"}],
  user: [{"tag": "circle", "cx": "12", "cy": "8", "r": "4"}, {"tag": "path", "d": "M4 21c0-4 3.6-7 8-7s8 3 8 7"}],
  chevr: [{"tag": "path", "d": "M9 6l6 6-6 6"}],
  chevd: [{"tag": "path", "d": "M6 9l6 6 6-6"}],
  x: [{"tag": "path", "d": "M6 6l12 12M18 6L6 18"}],
  play: [{"tag": "path", "d": "M8 5l11 7-11 7z"}],
  pause: [{"tag": "path", "d": "M8 5v14M16 5v14"}],
  stop: [{"tag": "rect", "x": "6", "y": "6", "width": "12", "height": "12", "rx": "2"}],
  sun: [{"tag": "circle", "cx": "12", "cy": "12", "r": "4"}, {"tag": "path", "d": "M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4"}],
  moon: [{"tag": "path", "d": "M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"}],
  monitor: [{"tag": "rect", "x": "3", "y": "4", "width": "18", "height": "12", "rx": "2"}, {"tag": "path", "d": "M8 20h8M12 16v4"}],
  link: [{"tag": "path", "d": "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"}],
  file: [{"tag": "path", "d": "M7 3h7l5 5v13H7z"}, {"tag": "path", "d": "M14 3v5h5"}],
  alert: [{"tag": "path", "d": "M12 4l9 16H3z"}, {"tag": "path", "d": "M12 10v4M12 17.5v.01"}],
  check: [{"tag": "path", "d": "M5 12.5l4.5 4.5L19 7"}],
  clock: [{"tag": "circle", "cx": "12", "cy": "12", "r": "9"}, {"tag": "path", "d": "M12 7v5l3 2"}],
  branch: [{"tag": "circle", "cx": "6", "cy": "5", "r": "2"}, {"tag": "circle", "cx": "6", "cy": "19", "r": "2"}, {"tag": "circle", "cx": "18", "cy": "9", "r": "2"}, {"tag": "path", "d": "M6 7v10M18 11c0 4-6 3-12 6"}],
  store: [{"tag": "path", "d": "M4 9l1.5-5h13L20 9M4 9v11h16V9M4 9a2.7 2.7 0 0 0 5.3 0 2.7 2.7 0 0 0 5.4 0 2.7 2.7 0 0 0 5.3 0"}],
  refresh: [{"tag": "path", "d": "M20 11a8 8 0 0 0-14-4L4 9M4 4v5h5M4 13a8 8 0 0 0 14 4l2-2M20 20v-5h-5"}],
  note: [{"tag": "path", "d": "M5 4h14v12l-5 5H5z"}, {"tag": "path", "d": "M14 21v-5h5M8 9h8M8 13h4"}],
  cube: [{"tag": "path", "d": "M12 3l8 4.5v9L12 21l-8-4.5v-9z"}, {"tag": "path", "d": "M12 12l8-4.5M12 12v9M12 12L4 7.5"}],
  bolt: [{"tag": "path", "d": "M13 3L5 14h6l-1 7 8-11h-6z"}],
  menu: [{"tag": "path", "d": "M4 6h16M4 12h16M4 18h16"}],
  eye: [{"tag": "path", "d": "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"}, {"tag": "circle", "cx": "12", "cy": "12", "r": "3"}],
  layers: [{"tag": "path", "d": "M12 3l9 5-9 5-9-5z"}, {"tag": "path", "d": "M3 13l9 5 9-5"}],
  cart: [{"tag": "path", "d": "M3 4h3l2.5 11h9L20 8H7"}, {"tag": "circle", "cx": "10", "cy": "19", "r": "1.3"}, {"tag": "circle", "cx": "17", "cy": "19", "r": "1.3"}],
};

/** The icon's shapes only, for drawing inside another SVG (the Agent Intelligence Map). */
export function IconShapes({ name }: { name: string }) {
  return (
    <>
      {(SHAPES[name] ?? []).map(({ tag, ...attrs }, i) => {
        const Tag = tag as "path" | "circle" | "rect";
        return <Tag key={i} {...attrs} />;
      })}
    </>
  );
}

export function Icon({ name, className = "h-4 w-4", title }: { name: string; className?: string; title?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={`shrink-0 ${className}`} fill="none" stroke="currentColor" strokeWidth="1.7"
      strokeLinecap="round" strokeLinejoin="round" role={title ? "img" : undefined} aria-label={title}
      aria-hidden={title ? undefined : true}>
      <IconShapes name={name} />
    </svg>
  );
}
