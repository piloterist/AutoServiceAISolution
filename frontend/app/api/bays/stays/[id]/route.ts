// «Удалить заезд» в истории бокса: только Админ (middleware.ts), заезд ложный.
import { NextRequest, NextResponse } from "next/server";

import { deleteBayStay } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function DELETE(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    await deleteBayStay(id, { id: user.id, fullName: user.fullName });
    return NextResponse.json({ ok: true });
  } catch (err) {
    return NextResponse.json({ error: err instanceof Error ? err.message : "Unknown error" }, { status: 502 });
  }
}
