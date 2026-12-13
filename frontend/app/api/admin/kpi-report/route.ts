// «Отчет по KPI» в карточке пользователя: входящие по выбранным источникам с перезвонами.
import { NextRequest, NextResponse } from "next/server";

import { getKpiReport } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";

export async function GET(request: NextRequest) {
  const q = request.nextUrl.searchParams;
  try {
    return NextResponse.json(
      await getKpiReport({
        start_date: q.get("start_date") ?? "",
        end_date: q.get("end_date") ?? "",
        lines: q.get("lines") ?? "",
        callback_minutes: q.get("callback_minutes") ?? "120",
      }),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
