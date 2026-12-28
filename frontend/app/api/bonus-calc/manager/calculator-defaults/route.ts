// Финансы -> Расчет бонусов -> Управляющий -> «Калькулятор»: значения по умолчанию формы.
import { NextResponse } from "next/server";

import { getManagerCalculatorDefaults, roleHasFlag } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function GET() {
  const user = await getCurrentUser();
  if (!user || !(await roleHasFlag(user.role, "bonus_calc"))) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    return NextResponse.json(await getManagerCalculatorDefaults());
  } catch (err) {
    return cashErrorResponse(err);
  }
}
