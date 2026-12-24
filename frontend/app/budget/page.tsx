import { FinanceView } from "@/components/budget/FinanceView";
import { getBonusFundYear, getBudgetYear, getReceivablesAging } from "@/lib/backend-api";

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
  let budget;
  let bonusFund;
  let receivables;
  let error: string | null = null;

  try {
    [budget, bonusFund, receivables] = await Promise.all([
      getBudgetYear(year),
      getBonusFundYear(year),
      getReceivablesAging(),
    ]);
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

      {budget && bonusFund && receivables && (
        <FinanceView
          initialBudget={budget}
          initialBonusFund={bonusFund}
          initialReceivables={receivables}
          initialTab={
            tab === "receivables"
              ? "receivables"
              : tab === "bonus"
                ? "bonus"
                : tab === "insurance"
                  ? "insurance"
                  : "budgets"
          }
        />
      )}
    </div>
  );
}
