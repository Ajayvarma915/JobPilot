// Built and served by the API itself (Start JobPilot.bat): same address, so no base is needed.
// While developing with `npm run dev` the API is on its own port.
//
// A built page that runs on this machine always talks to the address it was loaded from, even if a base address
// was compiled in. Otherwise the same build served on another port (the demo, or a second copy) would quietly
// read the data of whatever is on the compiled-in port. A hosted deployment with its own API address keeps it.
const configured = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, "");
const isThisMachine = (address: string) => /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/i.test(address);

export const API_BASE: string = import.meta.env.DEV
  ? (configured ?? "http://127.0.0.1:8000")
  : configured && !(isThisMachine(configured) && isThisMachine(window.location.origin))
    ? configured
    : "";

// Optional API token for a protected deployment (backend variable JOBPILOT_API_TOKEN).
// A VITE_ value is compiled into the public JavaScript, so use it only for a private,
// single-user deployment. Browser download links cannot carry the token.
const API_TOKEN = import.meta.env.VITE_API_TOKEN as string | undefined;

if (API_TOKEN) {
  const originalFetch = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (url.startsWith(API_BASE)) {
      const headers = new Headers(init?.headers);
      headers.set("Authorization", `Bearer ${API_TOKEN}`);
      return originalFetch(input, { ...init, headers });
    }
    return originalFetch(input, init);
  };
}
