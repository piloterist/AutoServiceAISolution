// All environment-specific values must come from env vars - never hardcode a
// client's backend URL here. NEXT_PUBLIC_* vars are baked in at build/runtime
// per deployed instance.
// On the server of the local mirror the backend is reached over the internal network (BACKEND_INTERNAL_URL),
// while the browser keeps the public NEXT_PUBLIC_API_URL; without BACKEND_INTERNAL_URL nothing changes.
export const API_URL =
  (typeof window === "undefined" ? process.env.BACKEND_INTERNAL_URL : undefined) ??
  process.env.NEXT_PUBLIC_API_URL ??
  "http://localhost:8000";
