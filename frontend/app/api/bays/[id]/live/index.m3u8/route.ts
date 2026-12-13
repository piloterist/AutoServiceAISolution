// Плейлист HLS живого видео бокса (сегменты берутся с бэкенда, куда их присылает узел).
import { NextResponse } from "next/server";

import { fetchBayLivePlaylist } from "@/lib/backend-api";

export const dynamic = "force-dynamic";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const playlist = await fetchBayLivePlaylist(id);
  if (playlist === null) return NextResponse.json({ error: "No video yet" }, { status: 404 });
  return new NextResponse(playlist, {
    headers: { "Content-Type": "application/vnd.apple.mpegurl", "Cache-Control": "no-store" },
  });
}
