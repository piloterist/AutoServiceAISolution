// Финансы -> Расчет бонусов: «Рассчитать бонус» (новая версия за месяц). Только роли с галкой.
import { NextRequest, NextResponse } from "next/server";

import { type BonusCalcGroupKey, calculateBonus, roleBonusCalcGroups } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(request: NextRequest, { params }: { params: Promise<{ group: string }> }) {
  const user = await getCurrentUser();
  if (!user) {
    return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
  }
  try {
    const { group } = await params;
    if (!(await roleBonusCalcGroups(user.role)).includes(group as BonusCalcGroupKey)) {
      return NextResponse.json({ error: "Нет доступа" }, { status: 403 });
    }
    const body = (await request.json()) as {
      year?: number;
      month?: number;
      excluded?: number[];
      signature?: string;
    };
    if (!body.year || !body.month) {
      return NextResponse.json({ error: "Укажите год и месяц" }, { status: 400 });
    }
    return NextResponse.json(
      await calculateBonus(
        group as BonusCalcGroupKey,
        Number(body.year),
        Number(body.month),
        user.fullName,
        body.excluded ?? [],
        body.signature,
      ),
      { status: 201 },
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
