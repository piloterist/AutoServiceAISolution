// Финансы -> Страховые -> «Скачать в Excel»: тот же отчёт книгой Excel (по листу на подзакладку).
import { NextResponse } from "next/server";

import { downloadInsuranceReport } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";

export async function GET() {
  try {
    const content = await downloadInsuranceReport();
    const today = new Date().toLocaleDateString("ru-RU").replaceAll("/", ".");
    const name = encodeURIComponent(`Аналитический отчет по страховым заказ-нарядам ${today}.xlsx`);
    return new NextResponse(content, {
      headers: {
        "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Content-Disposition": `attachment; filename*=UTF-8''${name}`,
        "Cache-Control": "no-store",
      },
    });
  } catch (err) {
    return cashErrorResponse(err);
  }
}
