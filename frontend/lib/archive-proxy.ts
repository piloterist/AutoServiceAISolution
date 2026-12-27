import "server-only";

import { NextRequest, NextResponse } from "next/server";

import { actorHeaders } from "@/lib/backend-api";
import { API_URL } from "@/lib/config";
import { getCurrentUser } from "@/lib/session";

/** Прокси видеоархива: проверяет вход, подставляет пользователя (бэкенд сам проверяет право
 * «Видеоархив» роли) и отдаёт ответ бэкенда как есть: плейлист HLS, сегмент, JSON. */
export async function archiveProxy(request: NextRequest, backendPath: string): Promise<NextResponse> {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  const url = new URL(backendPath, API_URL);
  request.nextUrl.searchParams.forEach((value, key) => url.searchParams.set(key, value));
  const hasBody = request.method === "POST" || request.method === "PUT";
  const headers: Record<string, string> = {
    Authorization: `Bearer ${process.env.BACKEND_API_TOKEN ?? ""}`,
    ...actorHeaders({ id: user.id, fullName: user.fullName }),
  };
  if (hasBody) headers["Content-Type"] = "application/json";
  const res = await fetch(url, {
    method: request.method,
    headers,
    body: hasBody ? await request.text() : undefined,
    cache: "no-store",
  });
  return new NextResponse(res.status === 204 ? null : await res.arrayBuffer(), {
    status: res.status,
    headers: {
      "Content-Type": res.headers.get("content-type") ?? "application/octet-stream",
      "Cache-Control": "no-store",
    },
  });
}
