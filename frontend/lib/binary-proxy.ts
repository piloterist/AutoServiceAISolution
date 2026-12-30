import "server-only";

import { NextRequest, NextResponse } from "next/server";

import { API_URL } from "@/lib/config";
import { getCurrentUser } from "@/lib/session";

/** Прокси бинарных ответов бэкенда (видео, миниатюры): проверяет вход, пробрасывает Range и отдаёт
 * поток как есть - без загрузки файла целиком в память (видео бывает десятки МБ). */
export async function binaryProxy(request: NextRequest, backendPath: string): Promise<NextResponse> {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  const headers: Record<string, string> = {
    Authorization: `Bearer ${process.env.BACKEND_API_TOKEN ?? ""}`,
  };
  const range = request.headers.get("range");
  if (range) headers.Range = range;
  const target = new URL(backendPath, API_URL);
  request.nextUrl.searchParams.forEach((value, key) => target.searchParams.set(key, value));
  const res = await fetch(target, { headers, cache: "no-store" });
  const out = new Headers();
  for (const name of ["content-type", "content-length", "content-range", "accept-ranges", "cache-control", "content-disposition"]) {
    const value = res.headers.get(name);
    if (value) out.set(name, value);
  }
  return new NextResponse(res.body, { status: res.status, headers: out });
}
