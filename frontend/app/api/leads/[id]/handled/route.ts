// «Обработано» в раскрытой заявке с сайта: комментарий обязателен, повторно нельзя.
import { NextRequest, NextResponse } from "next/server";

import { markLeadHandled } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    const body = (await request.json()) as { comment?: string };
    const comment = (body.comment ?? "").trim();
    if (!comment) return NextResponse.json({ error: "Напишите комментарий" }, { status: 422 });
    return NextResponse.json(await markLeadHandled(id, comment, { id: user.id, fullName: user.fullName }));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
