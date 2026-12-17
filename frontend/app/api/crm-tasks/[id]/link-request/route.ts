// Доска задач CRM: «Связать» - заявка на ремонт, созданная раньше звонка, привязывается к карточке.
import { NextRequest, NextResponse } from "next/server";

import { linkCrmTaskRequest } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    return NextResponse.json(await linkCrmTaskRequest(id, { id: user.id, fullName: user.fullName }));
  } catch (err) {
    return cashErrorResponse(err);
  }
}
