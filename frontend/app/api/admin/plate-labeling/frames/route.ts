// Кадры для разметки номеров (Настройки -> «Разметка номеров»). Только Админ: /api/admin/* закрыт
// в middleware.ts.
import { NextResponse } from "next/server";

import { getPlateFrames } from "@/lib/backend-api";

export async function GET() {
  try {
    return NextResponse.json(await getPlateFrames());
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    return NextResponse.json({ error: message }, { status: 502 });
  }
}
