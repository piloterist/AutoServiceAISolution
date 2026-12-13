// Источники звонков для списка «KPI» в карточке пользователя (Админ: /api/admin/*).
import { NextResponse } from "next/server";

import { getKpiSources } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";

export async function GET() {
  try {
    return NextResponse.json(await getKpiSources());
  } catch (err) {
    return cashErrorResponse(err);
  }
}
