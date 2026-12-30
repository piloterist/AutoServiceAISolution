// «Telegram» в окне «Видео механика»: просит у бэкенда подписанный список выбранных видео и отдаёт
// браузеру полный адрес списка - его откроет помощник ESP Send на компьютере.
import { NextRequest, NextResponse } from "next/server";

import { API_URL } from "@/lib/config";
import { getCurrentUser } from "@/lib/session";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  const res = await fetch(new URL("/api/v1/mechanic-videos/share", API_URL), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${process.env.BACKEND_API_TOKEN ?? ""}`,
      "Content-Type": "application/json",
    },
    body: await request.text(),
    cache: "no-store",
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) return NextResponse.json(body, { status: res.status });
  // Адрес бэкенда, который виден с компьютера пользователя (на проде - тот же публичный адрес).
  const publicBase = process.env.PUBLIC_BACKEND_URL || API_URL;
  return NextResponse.json({ ...body, manifest_url: new URL(body.manifest_path, publicBase).toString() });
}
