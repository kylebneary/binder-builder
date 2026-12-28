import { demoApi } from "./demoApi";

const BASE = "/api/v1";

/** VITE_DEMO_MODE swaps every call here for an in-browser mock (see demoApi.ts) -- it's how the
 * binder designer runs standalone with no FastAPI backend for the portfolio-site embed. */
const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === "true";

/** What went wrong, in the server's own words: its `detail` is written to be read by the user.
 * A string, a list of strings (every broken layout rule), or a list of field errors. */
export async function errorMessage(res: Response): Promise<string> {
  const text = await res.text();
  try {
    const { detail } = JSON.parse(text) as { detail?: unknown };
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((d) => {
          if (typeof d === "string") return d;
          const { loc, msg } = d as { loc?: string[]; msg?: string };
          return `${loc?.slice(1).join(" ") ?? ""}: ${msg ?? "not valid"}`;
        })
        .join(". ");
    }
  } catch {
    /* not JSON: fall through */
  }
  return `The server answered ${res.status}. Is the backend running?`;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  if (DEMO_MODE) return demoApi<T>(path, init);

  // A file upload sets its own content type, with the boundary between its parts.
  const headers =
    init?.body instanceof FormData ? undefined : { "Content-Type": "application/json" };
  const res = await fetch(`${BASE}${path}`, { headers, ...init });
  if (!res.ok) throw new Error(await errorMessage(res));
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}
