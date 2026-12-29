// Список видео механика для ЗН / записи планировщика / заезда.
import { NextRequest } from "next/server";

import { archiveProxy } from "@/lib/archive-proxy";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  return archiveProxy(request, "/api/v1/mechanic-videos");
}
