// Финансы -> Расчет бонусов: список версий закладки. Только роли с галкой «Расчет бонусов».
import { NextResponse } from "next/server";

import { type BonusCalcGroupKey, getBonusCalcGroup, roleHasFlag } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function GET(_request: Request, { params }: { params: Promise<{ group: string }> }) {
  const user = await getCurrentUser();
  if (!user || !(await roleHasFlag(user.role, "bonus_calc"))) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    const { group } = await params;
    return NextResponse.json(await getBonusCalcGroup(group as BonusCalcGroupKey));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
