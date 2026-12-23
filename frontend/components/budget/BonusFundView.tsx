"use client";

import type { BudgetYear } from "@/lib/backend-api";

import { BudgetView } from "./BudgetView";

/** Финансы -> Бонусный фонд (product ask, 2026-12-23): полная копия подлиста «Бюджеты» со своим
 * планом выручки (таблица bonus_fund_entries, API /api/bonus-fund). Сейчас это тот же экран;
 * правки, которые отличают его от «Бюджетов», вносятся здесь. */
export function BonusFundView({ initialData }: { initialData: BudgetYear }) {
  return (
    <BudgetView
      initialData={initialData}
      apiPath="/api/bonus-fund"
      hiddenWorkshopsKey="bonus-fund-hidden-workshops"
      fund="bonus"
    />
  );
}
