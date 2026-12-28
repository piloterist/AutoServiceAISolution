"use client";

import { useEffect, useMemo, useState } from "react";

import type { ManagerCalculatorDefaults } from "@/lib/backend-api";

const rub = (value: number) =>
  `${value.toLocaleString("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 0 })} ₽`;
const asNumber = (text: string) => {
  const value = Number(text.replace(/\s/g, "").replace(",", "."));
  return Number.isFinite(value) ? value : 0;
};
/** Целая сумма в поле: «7711064» показывается как «7 711 064» (обычные пробелы между разрядами). */
const groupDigits = (text: string) => {
  const digits = text.replace(/\D/g, "");
  return digits === "" ? "" : Number(digits).toLocaleString("ru-RU").replace(/\s/g, " ");
};
/** Процент: цифры и один разделитель (запятая или точка). */
const cleanPercent = (text: string) => text.replace(/[^\d.,]/g, "").replace(/([.,]).*?[.,]/g, "$1");

type ShopInput = { revenue: string; debt: string };

/** «Калькулятор» бонуса управляющего: моделирование расчёта. Выручка по цехам, процент дебиторки,
 * оклад и процент от прибыли подставлены из данных и настроек, но редактируются; расходы -
 * средние за период, не редактируются. Результат считается по кнопке «Посчитать».
 *   чистая прибыль = выручка - расходы; денежная прибыль = выручка - процент дебиторки - расходы;
 *   бонус = денежная прибыль x процент (при отрицательной - 0); доход = оклад + бонус. */
export function BonusCalculator({ onClose }: { onClose: () => void }) {
  const [defaults, setDefaults] = useState<ManagerCalculatorDefaults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [salary, setSalary] = useState("");
  const [rate, setRate] = useState("");
  const [extraRate, setExtraRate] = useState("0");
  const [shops, setShops] = useState<ShopInput[]>([]);
  const [shown, setShown] = useState(false);

  useEffect(() => {
    fetch("/api/bonus-calc/manager/calculator-defaults", { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        const data = body as ManagerCalculatorDefaults;
        setDefaults(data);
        setSalary(String(Math.round(data.salary)));
        setRate(String(data.rate));
        setShops(data.workshops.map((w) => ({ revenue: String(Math.round(w.revenue)), debt: String(w.debt_percent) })));
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить значения"));
  }, []);

  const result = useMemo(() => {
    if (!defaults) return null;
    const rows = defaults.workshops.map((shop, index) => {
      const revenue = asNumber(shops[index]?.revenue ?? "0");
      const debtPercent = asNumber(shops[index]?.debt ?? "0");
      // Расходы: постоянные + растущие x (выручка / средняя выручка). Дебиторка в рублях = выручка × процент: при росте выручки растёт пропорционально, поэтому сам процент не меняется (его можно поправить руками).
      const growth = shop.revenue > 0 ? revenue / shop.revenue : 1;
      const expenses = shop.fixed_expenses + shop.variable_expenses * growth;
      const net = revenue - expenses;
      const cash = revenue - (revenue * debtPercent) / 100 - expenses;
      const debt = (revenue * debtPercent) / 100;
      return { shop, revenue, debtPercent, debt, expenses, net, cash };
    });
    const cashTotal = rows.reduce((sum, row) => sum + row.cash, 0);
    const netTotal = rows.reduce((sum, row) => sum + row.net, 0);
    const totalRate = asNumber(rate) + asNumber(extraRate);
    const bonus = Math.max(0, cashTotal) * (totalRate / 100);
    return { rows, cashTotal, netTotal, totalRate, bonus, income: asNumber(salary) + bonus };
  }, [defaults, shops, salary, rate, extraRate]);

  if (error) return <p className="admin-form-error">{error}</p>;
  if (!defaults || !result) return <p className="admin-hint">Загрузка…</p>;

  const setShop = (index: number, patch: Partial<ShopInput>) => {
    setShops((current) => current.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    setShown(false);
  };

  return (
    <div className="bonus-calculator">
      <div className="bonus-calculator-top">
        <label className="admin-field">
          <span>Фиксированный оклад, ₽</span>
          <input type="text" inputMode="numeric" value={groupDigits(salary)} onChange={(e) => { setSalary(e.target.value.replace(/\D/g, "")); setShown(false); }} />
        </label>
        <label className="admin-field">
          <span>Процент от прибыли, %</span>
          <input type="text" inputMode="decimal" value={rate} onChange={(e) => { setRate(cleanPercent(e.target.value)); setShown(false); }} />
        </label>
        <label className="admin-field">
          <span>Доп. % от прибыли</span>
          <input type="text" inputMode="decimal" value={extraRate} onChange={(e) => { setExtraRate(cleanPercent(e.target.value)); setShown(false); }} />
        </label>
      </div>

      <table className="bonus-calculator-table">
        <thead>
          <tr>
            <th />
            {defaults.workshops.map((shop) => (
              <th key={shop.workshop_id}>{shop.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">Выручка в месяц, ₽</th>
            {defaults.workshops.map((shop, index) => (
              <td key={shop.workshop_id}>
                <input type="text" inputMode="numeric" value={groupDigits(shops[index]?.revenue ?? "")} onChange={(e) => setShop(index, { revenue: e.target.value.replace(/\D/g, "") })} />
              </td>
            ))}
          </tr>
          <tr>
            <th scope="row">Процент дебиторки, %</th>
            {defaults.workshops.map((shop, index) => (
              <td key={shop.workshop_id}>
                <input type="text" inputMode="decimal" value={shops[index]?.debt ?? ""} onChange={(e) => setShop(index, { debt: cleanPercent(e.target.value) })} />
              </td>
            ))}
          </tr>
          <tr>
            <th scope="row">Дебиторка в месяц, ₽</th>
            {result.rows.map((row) => (
              <td key={row.shop.workshop_id} className="bonus-calculator-fixed">{rub(row.debt)}</td>
            ))}
          </tr>
          <tr>
            <th scope="row">Расходы в месяц, ₽</th>
            {result.rows.map((row) => (
              <td key={row.shop.workshop_id} className="bonus-calculator-fixed">{rub(row.expenses)}</td>
            ))}
          </tr>
          {shown && (
            <>
              <tr className="bonus-calculator-result">
                <th scope="row">Чистая прибыль</th>
                {result.rows.map((row) => (
                  <td key={row.shop.workshop_id}>{rub(row.net)}</td>
                ))}
              </tr>
              <tr className="bonus-calculator-result">
                <th scope="row">Денежная прибыль</th>
                {result.rows.map((row) => (
                  <td key={row.shop.workshop_id}>{rub(row.cash)}</td>
                ))}
              </tr>
            </>
          )}
        </tbody>
      </table>

      <p className="admin-hint">
        Выручка и расходы - среднее за месяц с {defaults.period_from} по {defaults.period_to} (месяцев: {defaults.months});
        процент дебиторки - неоплаченная доля выручки за период по {defaults.debt_period_to} (свежий месяц ещё не оплачен).
        Расходы не редактируются и меняются вместе с выручкой: постоянные статьи остаются прежними, растущие
        (себестоимость, налоги, зарплата основных, премии, подряд, расходные материалы, откаты, банк и др.)
        пересчитываются пропорционально выручке. Дебиторка - процент от выручки.
        Чистая прибыль = выручка − расходы; денежная прибыль = выручка − дебиторка − расходы.
      </p>

      <div className="bonus-calculator-actions">
        <button type="button" className="admin-btn admin-btn-primary" onClick={() => setShown(true)}>
          Посчитать
        </button>
        <button type="button" className="admin-btn" onClick={onClose}>
          Закрыть
        </button>
      </div>

      {shown && (
        <div className="bonus-calculator-summary">
          <div>
            <span className="admin-hint">Чистая прибыль (всего)</span>
            <strong>{rub(result.netTotal)}</strong>
          </div>
          <div>
            <span className="admin-hint">Денежная прибыль (всего)</span>
            <strong>{rub(result.cashTotal)}</strong>
          </div>
          <div>
            <span className="admin-hint">
              Бонус = денежная прибыль × {result.totalRate.toLocaleString("ru-RU", { maximumFractionDigits: 2 })}%
              {asNumber(extraRate) !== 0 && ` (${asNumber(rate)}% + доп. ${asNumber(extraRate)}%)`}
            </span>
            <strong>{rub(result.bonus)}</strong>
          </div>
          <div className="bonus-calculator-income">
            <span className="admin-hint">Оклад + бонус</span>
            <strong>{rub(result.income)}</strong>
          </div>
        </div>
      )}
    </div>
  );
}
