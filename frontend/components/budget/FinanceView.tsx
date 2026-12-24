"use client";

import { useState } from "react";

import type { BudgetYear, ReceivablesAging } from "@/lib/backend-api";

import { BonusFundView } from "./BonusFundView";
import { BudgetView } from "./BudgetView";
import { ExpensesView } from "./ExpensesView";
import { InsuranceView } from "./InsuranceView";
import { ReceivablesAgingView } from "./ReceivablesAgingView";

type TabKey = "budgets" | "bonus" | "insurance" | "expenses" | "receivables";

const TABS: { key: TabKey; label: string }[] = [
  { key: "budgets", label: "Прибыль" },
  { key: "bonus", label: "Бонусный фонд" },
  { key: "insurance", label: "Страховые" },
  { key: "expenses", label: "Расходы" },
  { key: "receivables", label: "Дебиторская задолженность" },
];

export function FinanceView({
  initialBudget,
  initialBonusFund,
  initialReceivables,
  initialTab = "budgets",
}: {
  initialBudget: BudgetYear;
  initialBonusFund: BudgetYear;
  initialReceivables: ReceivablesAging;
  initialTab?: TabKey;
}) {
  const [tab, setTab] = useState<TabKey>(initialTab);

  return (
    <div>
      <div className="admin-tabs">
        {TABS.map((t) => (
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

      {tab === "budgets" && <BudgetView initialData={initialBudget} />}
      {tab === "bonus" && <BonusFundView initialData={initialBonusFund} />}
      {tab === "insurance" && <InsuranceView />}
      {tab === "expenses" && <ExpensesView />}
      {tab === "receivables" && <ReceivablesAgingView data={initialReceivables} />}
    </div>
  );
}
