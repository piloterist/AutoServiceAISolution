// Касса: search of the desk's entries by work-order number (earliest first).
import { NextRequest, NextResponse } from "next/server";

import { searchCashEntries } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function GET(request: NextRequest) {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });

  // No workshop_id = every desk (department) the user may see.
  const workshopId = request.nextUrl.searchParams.get("workshop_id");

  try {
    return NextResponse.json(
      await searchCashEntries(
        workshopId,
        request.nextUrl.searchParams.get("q") ?? "",
        { id: user.id, fullName: user.fullName },
        {
          parts: request.nextUrl.searchParams.get("parts") === "true",
          salary: request.nextUrl.searchParams.get("salary") === "true",
        },
      ),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
