// Финансы -> Расчет бонусов: «Показать расчет» (слепок цифр и формулы одной версии).
import { NextResponse } from "next/server";

import { deleteBonusCalc, getBonusCalcItem, roleBonusCalcGroups } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { ROLE_ADMIN } from "@/lib/auth";
import { getCurrentUser } from "@/lib/session";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const user = await getCurrentUser();
  if (!user) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    const { id } = await params;
    const item = await getBonusCalcItem(id);
    // Версия видна, только если роли открыта закладка её группы (Управляющий / Страховщик / Приемщики).
    if (!(await roleBonusCalcGroups(user.role)).includes(item.group_key)) {
      return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
    }
    return NextResponse.json(item);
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
