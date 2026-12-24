// Финансы -> Страховые: отчёт по страховым ЗН (онлайн) - см. components/budget/InsuranceView.tsx
// и backend services/insurance_report_service.py. Доступ - как у вкладки Финансы (middleware.ts).
import { NextRequest, NextResponse } from "next/server";

import { getInsuranceReport } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";

export async function GET(request: NextRequest) {
  try {
    return NextResponse.json(await getInsuranceReport(request.nextUrl.searchParams.get("fresh") === "true"));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
