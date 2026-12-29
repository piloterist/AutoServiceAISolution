// Серверные вызовы бэкенда для ESP Mobile (клиентские компоненты ходят через /api/mobile/*).
import { API_URL } from "@/lib/config";

export type MobilePlateResult = {
  plate: string | null;
  confidence: number;
  reliable: boolean;
  method?: string | null;
  elapsed_ms?: number | null;
  work_order: { work_order_id: string; work_order_number: string; plate: string } | null;
};

function headers(extra?: Record<string, string>): Record<string, string> {
  const token = process.env.BACKEND_API_TOKEN;
  if (!token) throw new Error("BACKEND_API_TOKEN is not set");
  return { Authorization: `Bearer ${token}`, ...extra };
}

async function parse(res: Response): Promise<MobilePlateResult> {
  if (!res.ok) {
    let detail = "";
    try {
      detail = ((await res.json()) as { detail?: string }).detail ?? "";
    } catch {
      /* не JSON */
    }
    throw new Error(detail || `Backend request failed: ${res.status}`);
  }
  return (await res.json()) as MobilePlateResult;
}

export async function lookupWorkOrderByPlate(plate: string): Promise<MobilePlateResult> {
  const url = new URL("/api/v1/mobile/work-order", API_URL);
  url.searchParams.set("plate", plate);
  return parse(await fetch(url, { headers: headers(), cache: "no-store" }));
}

export async function recognizePlatePhoto(
  image: ArrayBuffer,
  contentType: string,
  tight = false,
): Promise<MobilePlateResult> {
  const url = new URL("/api/v1/mobile/plate-recognition", API_URL);
  if (tight) url.searchParams.set("tight", "true");
  const res = await fetch(url, {
    method: "POST",
    headers: headers({ "Content-Type": contentType || "image/jpeg" }),
    body: image,
    cache: "no-store",
  });
  return parse(res);
}
