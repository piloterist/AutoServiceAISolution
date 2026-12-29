// Финансы -> Расчет бонусов: «Рассчитать» до «Сохранить» - расчёт без создания версии
// (цифры формы и строки листа «Прибыльность» за месяц с учётом исключённых блоков).
import { NextRequest, NextResponse } from "next/server";

import { type BonusCalcGroupKey, previewBonus, roleBonusCalcGroups } from "@/lib/backend-api";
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
    const body = (await request.json()) as { year?: number; month?: number; excluded?: number[] };
    if (!body.year || !body.month) {
      return NextResponse.json({ error: "Укажите год и месяц" }, { status: 400 });
    }
    return NextResponse.json(
      await previewBonus(group as BonusCalcGroupKey, Number(body.year), Number(body.month), body.excluded ?? []),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
