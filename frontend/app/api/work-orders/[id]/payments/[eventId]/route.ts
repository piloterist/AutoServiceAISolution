// Правка и удаление ручной оплаты. Право «Ручная оплата ЗН» проверяет и бэкенд.
import { NextRequest, NextResponse } from "next/server";

import { deleteManualPayment, updateManualPayment } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

type Params = { params: Promise<{ id: string; eventId: string }> };

export async function PUT(request: NextRequest, { params }: Params) {
  const { id, eventId } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    const body = (await request.json()) as { amount?: number | null; comment?: string };
    return NextResponse.json(
      await updateManualPayment(id, eventId, { amount: body.amount ?? null, comment: body.comment ?? "" }, user),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}

export async function DELETE(_request: NextRequest, { params }: Params) {
  const { id, eventId } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    await deleteManualPayment(id, eventId, user);
    return new NextResponse(null, { status: 204 });
  } catch (err) {
    return cashErrorResponse(err);
  }
}
