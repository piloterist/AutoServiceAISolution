// Рекомендации по автомобилю ЗН для окна по «лампочке»: клиентский компонент не может импортировать
// lib/backend-api.ts (он серверный), поэтому ходит сюда.
import { NextResponse } from "next/server";

import { getWorkOrderRecommendations } from "@/lib/backend-api";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    return NextResponse.json(await getWorkOrderRecommendations(id));
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    return NextResponse.json({ error: message }, { status: 502 });
  }
}
