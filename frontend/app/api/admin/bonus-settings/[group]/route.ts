// Настройки -> Расчеты бонусов: параметры расчёта закладки (для «Страховщика» - ступени шкалы и
// фиксированная часть оклада). Только Админ (middleware.ts: /api/admin/*).
import { NextRequest, NextResponse } from "next/server";

import {
  type BonusCalcConfig,
  type BonusCalcGroupKey,
  getBonusCalcSettings,
  saveBonusCalcSettings,
} from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";

export async function GET(_request: NextRequest, { params }: { params: Promise<{ group: string }> }) {
  try {
    const { group } = await params;
    return NextResponse.json(await getBonusCalcSettings(group as BonusCalcGroupKey));
  } catch (err) {
    return cashErrorResponse(err);
  }
}

export async function PUT(request: NextRequest, { params }: { params: Promise<{ group: string }> }) {
  try {
    const { group } = await params;
    const config = (await request.json()) as BonusCalcConfig;
    return NextResponse.json(await saveBonusCalcSettings(group as BonusCalcGroupKey, config));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
