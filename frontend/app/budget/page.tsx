import { FinanceView } from "@/components/budget/FinanceView";
import {
  getBonusFundYear,
  getBudgetYear,
  getReceivablesAging,
  roleBonusCalcGroups,
  roleFinanceBonusOnly,
} from "@/lib/backend-api";
import { ROLE_ADMIN } from "@/lib/auth";
import { getCurrentUser } from "@/lib/session";

// Same reasoning as app/leads/page.tsx - never statically prerendered,
// this always needs a fresh backend read.
export const dynamic = "force-dynamic";

export default async function FinancePage({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string }>;
}) {
  const { tab } = await searchParams;
  const year = new Date().getFullYear();
  const user = await getCurrentUser();
  const isAdmin = user?.role === ROLE_ADMIN;
  const bonusCalcGroups = user ? await roleBonusCalcGroups(user.role) : [];
  const canBonusCalc = bonusCalcGroups.length > 0;
  const bonusOnly = user ? await roleFinanceBonusOnly(user.role) : false;
  let budget;
  let bonusFund;
  let receivables;
  let error: string | null = null;

  try {
    if (!bonusOnly) {
      [budget, bonusFund, receivables] = await Promise.all([
        getBudgetYear(year),
        getBonusFundYear(year),
        getReceivablesAging(),
      ]);
    }
  } catch (err) {
    error = err instanceof Error ? err.message : "Unknown error";
  }

  return (
    <div className="wide-page finance-page">
      <h1>Финансы</h1>

      {error && (
        <div className="card" style={{ borderColor: "var(--down)" }}>
          <p>Не удалось загрузить данные: {error}</p>
        </div>
      )}

      {bonusOnly && canBonusCalc && (
        // Лист «Финансы» закрыт роли: открыта только закладка «Расчет бонусов» (данные других закладок не грузятся).
        <FinanceView bonusOnly canBonusCalc bonusCalcGroups={bonusCalcGroups} isAdmin={isAdmin} initialTab="bonus_calc" />
      )}

      {budget && bonusFund && receivables && (
        <FinanceView
          initialBudget={budget}
          initialBonusFund={bonusFund}
          initialReceivables={receivables}
          canBonusCalc={canBonusCalc}
          bonusCalcGroups={bonusCalcGroups}
          isAdmin={isAdmin}
          initialTab={
            tab === "receivables"
              ? "receivables"
              : tab === "bonus"
                ? "bonus"
                : tab === "insurance"
                  ? "insurance"
                  : tab === "bonus_calc" && canBonusCalc
                    ? "bonus_calc"
                    : "budgets"
          }
        />
      )}
    </div>
  );
}
