import "server-only";

import { cookies } from "next/headers";

import { getEmployees, getOrgUsers } from "@/lib/backend-api";
import { readSessionToken, SESSION_COOKIE_NAME, type SessionUser } from "@/lib/auth";

/** Resolves the current request's logged-in user from the signed cookie -
 * factored out of app/layout.tsx so route handlers (Planner proxy routes,
 * which need the actor's id/name for audit logging) can reuse it. Only
 * usable where next/headers' `cookies()` works (Server Components, Route
 * Handlers) - never in Edge middleware, which reads the cookie itself
 * (see middleware.ts). */
export async function getCurrentUser(): Promise<SessionUser | null> {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  return readSessionToken(token);
}

/** Как getCurrentUser, но «подразделение / цех / вид ремонта по умолчанию» берутся из базы, а не
 * из cookie. Админ не вылетает из сессии по ежедневному выходу, и его cookie хранит значения
 * на момент входа (2026-12-17: цех в настройках поменяли, а Боксы открывались на старом).
 * Нет цеха у пользователя - берём цех сотрудника справочника, к которому привязан вход.
 * Сбой бэкенда - остаются значения из cookie. */
export async function getCurrentUserFresh(): Promise<SessionUser | null> {
  const user = await getCurrentUser();
  if (!user) return null;
  try {
    const record = (await getOrgUsers()).find((u) => u.id === user.id);
    if (!record) return user;
    let departmentId = record.department_id;
    let workshopId = record.workshop_id;
    if ((!departmentId || !workshopId) && record.employee_id) {
      const employee = (await getEmployees()).find((e) => e.id === record.employee_id);
      departmentId = departmentId ?? employee?.department_id ?? null;
      workshopId = workshopId ?? employee?.workshop_id ?? null;
    }
    return {
      ...user,
      departmentId,
      workshopId,
      defaultRepairType: record.default_repair_type ?? user.defaultRepairType,
    };
  } catch {
    return user;
  }
}
