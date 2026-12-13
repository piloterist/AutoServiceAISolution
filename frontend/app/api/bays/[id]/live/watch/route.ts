// Живое видео: страница раз в несколько секунд сообщает «я смотрю» - узел держит ffmpeg включённым.
import { NextResponse } from "next/server";

import { watchBayLive } from "@/lib/backend-api";

export async function POST(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    return NextResponse.json(await watchBayLive(id), { headers: { "Cache-Control": "no-store" } });
  } catch (err) {
    return NextResponse.json({ error: err instanceof Error ? err.message : "Unknown error" }, { status: 502 });
  }
}
