// Запись планировщика: задача доски по телефону записи (любой столбец, кроме «На контроле») или null.
import { NextRequest, NextResponse } from "next/server";

import { getCrmTaskByPhone } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function GET(request: NextRequest) {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    return NextResponse.json(await getCrmTaskByPhone(request.nextUrl.searchParams.get("phone") ?? ""));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
