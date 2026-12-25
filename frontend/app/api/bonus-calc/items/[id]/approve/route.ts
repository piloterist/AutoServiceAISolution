// Финансы -> Расчет бонусов: «Утвердить» (отметка «Выплачено» у версии). Только роли с галкой.
import { NextResponse } from "next/server";

import { approveBonusCalc, roleHasFlag } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const user = await getCurrentUser();
  if (!user || !(await roleHasFlag(user.role, "bonus_calc"))) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    const { id } = await params;
    return NextResponse.json(await approveBonusCalc(id, user.fullName));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
