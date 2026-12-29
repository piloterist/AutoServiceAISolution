// ESP Mobile: все куски видео загружены - собрать и сохранить (пользователь подставляется из сессии).
import { NextRequest } from "next/server";

import { archiveProxy } from "@/lib/archive-proxy";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  return archiveProxy(request, "/api/v1/mobile/video");
}
