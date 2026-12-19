// Per-environment settings the page needs, and nothing secret. This file is public: it is served to every visitor.
//
// The page and the API are SAME-ORIGIN in every supported setup:
//   local server        http://127.0.0.1:8080          page and /api from one process
//   AWS (CloudFront)    https://<distribution domain>  page from S3, /api/* routed to the API by CloudFront
// So every request is a relative path, the HttpOnly session cookie stays first-party (SameSite=Strict), and no CORS is needed.
//
// `apiBase` exists so an environment can say where /api lives, but it is only honoured when it is "" (this origin) or exactly this origin. A different
// origin would need CORS with credentials and a weaker cookie, which this application deliberately does not do, so it is refused at start-up
// instead of failing later in a confusing way. Never put a token, key, password or personal detail in this file.

export const RUNTIME = Object.freeze({ apiBase: "" });

export function apiUrl(path, base = RUNTIME.apiBase, here = typeof location === "object" ? location.origin : "") {
  if (typeof path !== "string" || !path.startsWith("/")) throw new Error("API paths are relative to the site root.");
  if (!base) return path;
  if (base.replace(/\/$/, "") !== here) throw new Error("Cross-origin API addresses are not supported: the page and the API must share one origin.");
  return path;
}
