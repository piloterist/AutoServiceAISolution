"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { columnOf } from "@/components/crm/columns";
import type { CrmTask } from "@/lib/backend-api";

/** Внизу записи планировщика: «Перейти к задаче» на доске задач CRM + её текущий столбец ниже.
 * Задача ищется по телефону записи и может быть в любом столбце, кроме «На контроле» (осмотр
 * записали, потом заявка, потом отказ - а запись в планировщике остаётся). Две записи одного
 * клиента ведут на одну и ту же задачу - это нормально (первая на осмотр, вторая на ремонт).
 * Нет телефона или задачи - ничего не показывает. */
export function TaskLinkButton({ phone, backHref }: { phone: string; backHref?: string }) {
  const [task, setTask] = useState<CrmTask | null>(null);

  useEffect(() => {
    setTask(null);
    if (phone.replace(/\D/g, "").length < 10) return;
    let cancelled = false;
    fetch(`/api/crm-tasks/by-phone?phone=${encodeURIComponent(phone)}`, { cache: "no-store" })
      .then((res) => (res.ok ? (res.json() as Promise<CrmTask | null>) : null))
      .then((data) => {
        if (!cancelled) setTask(data);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [phone]);

  if (!task) return null;
  const column = columnOf(task.status);
  const query = new URLSearchParams({ tab: "board", task: task.id });
  if (task.workshop_id) query.set("workshop", task.workshop_id);
  // Откуда пришли: в окне задачи появится кнопка «Назад в планировщик» (принимаются только /planner...).
  if (backHref) query.set("back", backHref);
  return (
    <Link href={`/telephony?${query.toString()}`} className="admin-btn planner-task-link">
      <span>Перейти к задаче</span>
      <small>
        {column.icon} {column.title}
      </small>
    </Link>
  );
}
