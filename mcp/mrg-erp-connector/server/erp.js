// Minimal client for the erp_ai endpoints on the MRG ERP (Frappe).
// Every call runs as the user who owns the API key, so ERP permissions always apply.

const TIMEOUT_MS = 90_000;

export class ErpError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export function normaliseBaseUrl(raw) {
  let url = String(raw || "").trim().replace(/\/+$/, "");
  if (!url) throw new ErpError("ERP base URL is not set. Add it in the connector settings.");
  if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
  const parsed = new URL(url);
  const local = ["localhost", "127.0.0.1"].includes(parsed.hostname) || parsed.hostname.endsWith(".local");
  if (parsed.protocol !== "https:" && !local) {
    throw new ErpError("The ERP base URL must start with https:// so your API key is sent encrypted.");
  }
  return url;
}

// Turn a Frappe error response into one readable sentence.
export function frappeErrorMessage(body, status) {
  if (status === 401 || /AuthenticationError/.test(body?.exc_type || body?.exception || "")) {
    return "The ERP did not accept your API key and secret. Generate new keys in the ERP and enter them again.";
  }
  if (!body || typeof body !== "object") return `ERP returned HTTP ${status}.`;
  if (body._server_messages) {
    try {
      const msgs = JSON.parse(body._server_messages).map((m) => {
        try {
          return JSON.parse(m).message;
        } catch {
          return m;
        }
      });
      const text = msgs.filter(Boolean).join(" ").replace(/<[^>]+>/g, "");
      if (text) return text;
    } catch {
      /* fall through */
    }
  }
  if (body.exception) {
    const last = String(body.exception).split("\n").filter(Boolean).pop() || "";
    return last.replace(/^[\w.]+(Error|Denied|Exception):\s*/, "") || `ERP returned HTTP ${status}.`;
  }
  if (status === 401 || status === 403) return "The ERP refused the request. Check your API key and secret, and your ERP roles.";
  return `ERP returned HTTP ${status}.`;
}

export class ErpClient {
  constructor({ baseUrl, apiKey, apiSecret, siteHost, fetchImpl }) {
    this.baseUrl = normaliseBaseUrl(baseUrl);
    if (!apiKey || !apiSecret) throw new ErpError("API key and secret are not set. Add them in the connector settings.");
    this.auth = `token ${String(apiKey).trim()}:${String(apiSecret).trim()}`;
    this.siteHost = siteHost; // only for local testing against a multi-site bench
    this.fetch = fetchImpl || fetch;
  }

  async call(method, args = {}) {
    const body = Object.fromEntries(Object.entries(args).filter(([, v]) => v !== undefined && v !== null && v !== ""));
    const headers = { Authorization: this.auth, "Content-Type": "application/json", Accept: "application/json" };
    if (this.siteHost) headers.Host = this.siteHost;
    let res;
    try {
      res = await this.fetch(`${this.baseUrl}/api/method/${method}`, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
    } catch (e) {
      const reason = e?.name === "TimeoutError" ? "timed out" : e?.cause?.code || e?.message || "network error";
      throw new ErpError(`Could not reach the ERP at ${this.baseUrl} (${reason}).`);
    }
    let json = null;
    const text = await res.text();
    try {
      json = JSON.parse(text);
    } catch {
      /* not JSON */
    }
    if (!res.ok) throw new ErpError(frappeErrorMessage(json, res.status), res.status);
    if (!json || !("message" in json)) throw new ErpError("Unexpected reply from the ERP (is the erp_ai app installed?).");
    return json.message;
  }
}
