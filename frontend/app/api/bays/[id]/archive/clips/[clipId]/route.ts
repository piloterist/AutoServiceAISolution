// Видеоархив бокса: прокси к бэкенду (право «Видеоархив» проверяет бэкенд).
import { NextRequest } from "next/server";

import { archiveProxy } from "@/lib/archive-proxy";

export const dynamic = "force-dynamic";

export async function DELETE(request: NextRequest, { params }: { params: Promise<{ id: string; clipId: string }> }) {
  const { id, clipId } = await params;
  return archiveProxy(request, `/api/v1/bays/${id}/archive/clips/${clipId}`);
}
