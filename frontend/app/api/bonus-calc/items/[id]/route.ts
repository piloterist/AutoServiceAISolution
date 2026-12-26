// Финансы -> Расчет бонусов: «Показать расчет» (слепок цифр и формулы одной версии).
import { NextResponse } from "next/server";

import { deleteBonusCalc, getBonusCalcItem, roleHasFlag } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { ROLE_ADMIN } from "@/lib/auth";
import { getCurrentUser } from "@/lib/session";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const user = await getCurrentUser();
  if (!user || !(await roleHasFlag(user.role, "bonus_calc"))) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    const { id } = await params;
    return NextResponse.json(await getBonusCalcItem(id));
  } catch (err) {
    return cashErrorResponse(err);
  }
}

/** Удалить версию расчёта (и утверждённую): только Админ; подтверждение - в окне на странице. */
export async function DELETE(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const user = await getCurrentUser();
  if (!user || user.role !== ROLE_ADMIN) {
    return NextResponse.json({ error: "Удалять расчёты может только Админ" }, { status: 403 });
  }
  try {
    const { id } = await params;
    await deleteBonusCalc(id);
    return new NextResponse(null, { status: 204 });
  } catch (err) {
    return cashErrorResponse(err);
  }
}
