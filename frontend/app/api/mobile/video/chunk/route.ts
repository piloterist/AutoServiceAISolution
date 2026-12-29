// ESP Mobile: один кусок видео (≈2 МБ) - как есть на бэкенд.
import { NextRequest, NextResponse } from "next/server";

import { API_URL } from "@/lib/config";
import { getCurrentUser } from "@/lib/session";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  const url = new URL("/api/v1/mobile/video/chunk", API_URL);
  request.nextUrl.searchParams.forEach((value, key) => url.searchParams.set(key, value));
  const res = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${process.env.BACKEND_API_TOKEN ?? ""}`,
      "Content-Type": "application/octet-stream",
    },
    body: await request.arrayBuffer(),
    cache: "no-store",
  });
  if (res.status === 204) return new NextResponse(null, { status: 204 });
  return NextResponse.json(await res.json().catch(() => ({ error: `HTTP ${res.status}` })), { status: res.status });
}
