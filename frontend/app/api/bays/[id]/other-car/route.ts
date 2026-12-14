// «Это другая машина» в форме ручного ввода: делит заезд (выезд прежней + новый заезд).
import { NextRequest, NextResponse } from "next/server";

import { createBayOtherCar } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    const body = (await request.json()) as { plate?: string | null; occurred_at?: string | null };
    return NextResponse.json(
      await createBayOtherCar(
        id,
        { plate: body.plate ?? null, occurred_at: body.occurred_at ?? null },
        { id: user.id, fullName: user.fullName },
      ),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
