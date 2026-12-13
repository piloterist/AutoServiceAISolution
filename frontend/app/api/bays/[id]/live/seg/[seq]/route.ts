// Сегмент живого видео бокса (MPEG-TS).
import { NextResponse } from "next/server";

import { fetchBayLiveSegment } from "@/lib/backend-api";

export const dynamic = "force-dynamic";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string; seq: string }> }) {
  const { id, seq } = await params;
  const segment = await fetchBayLiveSegment(id, seq);
  if (!segment) return NextResponse.json({ error: "Segment not found" }, { status: 404 });
  return new NextResponse(segment.body, {
    headers: { "Content-Type": "video/mp2t", "Cache-Control": "no-store" },
  });
}
