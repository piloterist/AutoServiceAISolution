import { NextRequest, NextResponse } from "next/server";

import { writePlateFrame, type PlateFrame } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

export async function PUT(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });

  const payload = (await request.json()) as { status: PlateFrame["status"]; box?: number[] | null };
  try {
    return NextResponse.json(await writePlateFrame(id, payload, { id: user.id, fullName: user.fullName }));
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    return NextResponse.json({ error: message }, { status: message.includes("422") ? 422 : 502 });
  }
}
