"use client";

import { useState } from "react";

import type { BonusCalcGroupKey, BudgetYear, ReceivablesAging } from "@/lib/backend-api";

import { BonusCalcView } from "./BonusCalcView";
import { BonusFundView } from "./BonusFundView";
import { BudgetView } from "./BudgetView";
import { ExpensesView } from "./ExpensesView";
import { InsuranceView } from "./InsuranceView";
import { ReceivablesAgingView } from "./ReceivablesAgingView";

type TabKey = "budgets" | "bonus" | "insurance" | "expenses" | "receivables" | "bonus_calc";

const TABS: { key: TabKey; label: string }[] = [
  { key: "budgets", label: "Прибыль" },
  { key: "bonus", label: "Бонусный фонд" },
  { key: "insurance", label: "Страховые" },
  { key: "expenses", label: "Расходы" },
  { key: "receivables", label: "Дебиторская задолженность" },
  { key: "bonus_calc", label: "Расчет бонусов" },
];

export function FinanceView({
  initialBudget,
  initialBonusFund,
  initialReceivables,
  bonusOnly = false,
  initialTab = "budgets",
  canBonusCalc = false,
  bonusCalcGroups = [],
  isAdmin = false,
}: {
  initialBudget?: BudgetYear;
  initialBonusFund?: BudgetYear;
  initialReceivables?: ReceivablesAging;
  /** Лист «Финансы» закрыт роли: на нём только закладка «Расчет бонусов». */
  bonusOnly?: boolean;
  initialTab?: TabKey;
  /** Право роли «Расчет бонусов» (Настройки -> Права доступа). */
  canBonusCalc?: boolean;
  /** Какие закладки «Расчета бонусов» видны роли (Настройки -> Права доступа). */
  bonusCalcGroups?: BonusCalcGroupKey[];
  isAdmin?: boolean;
}) {
  const [tab, setTab] = useState<TabKey>(initialTab);

  return (
    <div>
      <div className="admin-tabs">
        {TABS.filter((t) => (bonusOnly ? t.key === "bonus_calc" : t.key !== "bonus_calc" || canBonusCalc)).map((t) => (
          <button
            key={t.key}
            type="button"
            className={t.key === tab ? "admin-tab admin-tab--on" : "admin-tab"}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {!bonusOnly && tab === "budgets" && initialBudget && <BudgetView initialData={initialBudget} />}
      {!bonusOnly && tab === "bonus" && initialBonusFund && <BonusFundView initialData={initialBonusFund} />}
      {!bonusOnly && tab === "insurance" && <InsuranceView />}
      {!bonusOnly && tab === "expenses" && <ExpensesView />}
      {!bonusOnly && tab === "receivables" && initialReceivables && <ReceivablesAgingView data={initialReceivables} />}
      {tab === "bonus_calc" && canBonusCalc && <BonusCalcView isAdmin={isAdmin} allowedGroups={bonusCalcGroups} canApprove={!bonusOnly} />}
    </div>
  );
}
