// «Исправить»: указать заказ-наряд вручную (машина без номера или иностранная); ошибка закрывается.
import { NextRequest, NextResponse } from "next/server";

import { linkBayIssueWorkOrder } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  const body = (await request.json().catch(() => ({}))) as { work_order_id?: string; note?: string | null };
  if (!body.work_order_id) return NextResponse.json({ error: "work_order_id is required" }, { status: 422 });
  try {
    return NextResponse.json(
      await linkBayIssueWorkOrder(id, body.work_order_id, body.note ?? null, { id: user.id, fullName: user.fullName }),
    );
  } catch (err) {
    return NextResponse.json({ error: err instanceof Error ? err.message : "Unknown error" }, { status: 502 });
  }
}
