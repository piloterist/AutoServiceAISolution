// Слесарный: мастер-приёмщик дня цеха - список за период и выбор/снятие на день.
import { NextRequest, NextResponse } from "next/server";

import { getDayMasters, setDayMaster } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ workshopId: string }> },
) {
  const { workshopId } = await params;
  const dateFrom = request.nextUrl.searchParams.get("date_from") ?? "";
  const dateTo = request.nextUrl.searchParams.get("date_to") ?? "";
  try {
    return NextResponse.json(await getDayMasters(workshopId, dateFrom, dateTo));
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    return NextResponse.json({ error: message }, { status: 502 });
  }
}

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ workshopId: string }> },
) {
  const { workshopId } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });

  const payload = (await request.json()) as { day: string; employee_id: string | null };
  try {
    const saved = await setDayMaster(workshopId, payload, { id: user.id, fullName: user.fullName });
    return NextResponse.json(saved);
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    const status = message.includes("422") ? 422 : 502;
    return NextResponse.json({ error: message }, { status });
  }
}
