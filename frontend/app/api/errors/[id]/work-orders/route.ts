// «Исправить» в листе «Ошибки»: заказ-наряды цеха, где возникла ошибка (поиск по тексту).
import { NextRequest, NextResponse } from "next/server";

import { searchBayIssueWorkOrders } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function GET(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    return NextResponse.json(await searchBayIssueWorkOrders(id, request.nextUrl.searchParams.get("q") ?? ""));
  } catch (err) {
    return NextResponse.json({ error: err instanceof Error ? err.message : "Unknown error" }, { status: 502 });
  }
}
