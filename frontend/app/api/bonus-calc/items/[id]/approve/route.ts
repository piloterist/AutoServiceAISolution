// Финансы -> Расчет бонусов: «Утвердить» (отметка «Выплачено» у версии). Только роли с галкой.
import { NextResponse } from "next/server";

import {
  approveBonusCalc,
  getBonusCalcItem,
  roleBonusCalcGroups,
  roleFinanceBonusOnly,
} from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const user = await getCurrentUser();
  if (!user) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  // Доступ только к «Расчету бонусов» (лист «Финансы» закрыт) - утверждать нельзя.
  if (await roleFinanceBonusOnly(user.role)) {
    return NextResponse.json({ error: "Утверждать расчёты можно при доступе к листу «Финансы»" }, { status: 403 });
  }
  try {
    const { id } = await params;
    const item = await getBonusCalcItem(id);
    if (!(await roleBonusCalcGroups(user.role)).includes(item.group_key)) {
      return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
    }
    return NextResponse.json(await approveBonusCalc(id, user.fullName));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
