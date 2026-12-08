// Ручная правка звонка (цех / «Целевой») - вкладки «Звонки» и «Конверсия звонков». Автор правки
// передаётся в бэкенд для журнала изменений.
import { NextRequest, NextResponse } from "next/server";

import { updateTelephonyCall } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function PATCH(request: NextRequest, { params }: { params: Promise<{ callId: string }> }) {
  const { callId } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });

  const body = (await request.json()) as { workshop_id?: string; is_target?: boolean };
  try {
    return NextResponse.json(await updateTelephonyCall(callId, body, { id: user.id, fullName: user.fullName }));
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    const status = message.includes("422") ? 422 : message.includes("404") ? 404 : 502;
    return NextResponse.json({ error: message }, { status });
  }
}
