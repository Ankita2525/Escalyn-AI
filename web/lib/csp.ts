// Content-Security-Policy for the embeddable widget. `frame-ancestors` is what stops other
// sites from embedding it. It is not authentication: the API checks tokens regardless.

const ORIGIN = /^https?:\/\/[a-z0-9.-]+(:\d{1,5})?$/;

export function widgetCsp(options: {
  nonce: string;
  apiOrigin: string;
  allowedOrigins: string[];
  dev: boolean;
}): string {
  // Re-validated here so a bad stored value can never inject another directive.
  const ancestors = options.allowedOrigins.filter((o) => ORIGIN.test(o));
  const script = `'self' 'nonce-${options.nonce}' 'strict-dynamic'`;
  return [
    "default-src 'self'",
    `script-src ${script}${options.dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src 'self' ${options.apiOrigin}${options.dev ? " ws:" : ""}`,
    `frame-ancestors ${ancestors.length ? ancestors.join(" ") : "'none'"}`,
    "base-uri 'none'",
    "object-src 'none'",
    "form-action 'self'",
  ].join("; ");
}
