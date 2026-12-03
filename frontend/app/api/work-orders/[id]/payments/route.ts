// «Внести оплату» на карточке заказ-наряда. Право «Ручная оплата ЗН» проверяет и бэкенд.
import { NextRequest, NextResponse } from "next/server";

import { createManualPayment } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    const body = (await request.json()) as { amount?: number | null; comment?: string };
    return NextResponse.json(
      await createManualPayment(id, { amount: body.amount ?? null, comment: body.comment ?? "" }, user),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
