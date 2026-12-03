// Доска задач CRM: список карточек (с автопереходами по планировщику/заявкам/заказ-нарядам)
// и «На контроль» у звонка телефонии (цех обязателен).
import { NextRequest, NextResponse } from "next/server";

import { createCrmTask, getCrmTasks, roleHasFlag } from "@/lib/backend-api";
import { cashErrorResponse } from "@/lib/cash-errors";
import { getCurrentUser } from "@/lib/session";

export async function GET(request: NextRequest) {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  const params = request.nextUrl.searchParams;
  try {
    // Фильтр по сотруднику - право «Выбор сотрудника на доске задач»; без него всегда «Все».
    const employeeId = (await roleHasFlag(user.role, "task_board_employee_filter")) ? params.get("employee_id") : null;
    return NextResponse.json(await getCrmTasks(params.get("workshop_id"), params.get("archived") === "1", employeeId));
  } catch (err) {
    return cashErrorResponse(err);
  }
}

export async function POST(request: NextRequest) {
  const user = await getCurrentUser();
  if (!user) return NextResponse.json({ error: "Not authenticated" }, { status: 401 });
  try {
    const body = (await request.json()) as {
      call_id?: string | null;
      lead_id?: string | null;
      workshop_id?: string;
      employee_id?: string | null;
    };
    if (!body.call_id && !body.lead_id) {
      return NextResponse.json({ error: "Не указан звонок или заявка" }, { status: 422 });
    }
    if (!body.workshop_id) return NextResponse.json({ error: "Выберите цех" }, { status: 422 });
    return NextResponse.json(
      await createCrmTask(
        { callId: body.call_id, leadId: body.lead_id },
        body.workshop_id,
        body.employee_id || null,
        { id: user.id, fullName: user.fullName },
      ),
    );
  } catch (err) {
    return cashErrorResponse(err);
  }
}
