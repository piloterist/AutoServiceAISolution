// «Отменить выезд» в истории бокса: удалить последний выезд, машина остаётся в боксе.
import { NextRequest, NextResponse } from "next/server";

import { cancelBayStayExit } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    return NextResponse.json(await cancelBayStayExit(id, { id: user.id, fullName: user.fullName }));
  } catch (err) {
    return NextResponse.json({ error: err instanceof Error ? err.message : "Unknown error" }, { status: 502 });
  }
}
