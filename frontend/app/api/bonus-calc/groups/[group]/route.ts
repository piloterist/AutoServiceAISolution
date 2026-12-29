// Финансы -> Расчет бонусов: список версий закладки. Только роли с галкой «Расчет бонусов».
import { NextResponse } from "next/server";

import { type BonusCalcGroupKey, getBonusCalcGroup, roleBonusCalcGroups } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function GET(_request: Request, { params }: { params: Promise<{ group: string }> }) {
  const user = await getCurrentUser();
  if (!user) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    const { group } = await params;
    if (!(await roleBonusCalcGroups(user.role)).includes(group as BonusCalcGroupKey)) {
      return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
    }
    return NextResponse.json(await getBonusCalcGroup(group as BonusCalcGroupKey));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
