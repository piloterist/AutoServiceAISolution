import { NextRequest } from "next/server";

import { binaryProxy } from "@/lib/binary-proxy";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return binaryProxy(request, `/api/v1/mechanic-videos/${encodeURIComponent(id)}/thumbnail`);
}
