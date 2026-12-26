"use client";

import { useMemo, useState } from "react";

import type { ManagerBonusDetails } from "@/lib/backend-api";

const rub = (value: number | null | undefined) =>
  value === null || value === undefined
    ? "—"
    : `${value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ₽`;
const num = (value: number) =>
  value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const percent = (value: number) => `${(value * 100).toLocaleString("ru-RU", { maximumFractionDigits: 2 })}%`;
// «Основной» - название строки в закладке «Бонусный фонд»; у самих ЗН вид ремонта - «Текущий».
const KIND = { main: "Текущий", internal: "Внутренний" } as const;

/** Номер ЗН ссылкой на карточку (в новой вкладке, чтобы не потерять открытое окно расчёта). */
function OrderLink({ id, number }: { id?: string; number: string }) {
  if (!id) return <>{number}</>;
  return (
    <a href={`/work-orders/${id}`} target="_blank" rel="noopener noreferrer" className="insurance-link">
      {number}
    </a>
  );
}

/** Расчёт бонуса «Управляющего»: форма (по образцу слайда «Страховщика», в одну компактную строку) и
 * списки ЗН: «ЗН месяца» (выручка, оплаты на конец месяца) и «Оплаты прошлых месяцев» (доначисление).
 * Цифры берутся из слепка расчёта (details) и в версии не меняются. */
export function BonusManagerForm({ details }: { details: ManagerBonusDetails }) {
  const [tab, setTab] = useState<"orders" | "late">("orders");
  const asOf = new Date(details.as_of).toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow" });
  const ordersTotal = useMemo(
    () => ({
      amount: details.orders.reduce((s, o) => s + o.amount, 0),
      paid: details.orders.reduce((s, o) => s + o.paid, 0),
      unpaid: details.orders.reduce((s, o) => s + o.unpaid, 0),
      payments: details.orders.reduce((s, o) => s + o.payments, 0),
    }),
    [details.orders],
  );
  const lateTotal = useMemo(
    () => ({
      received: details.late_orders.reduce((s, o) => s + o.received, 0),
      credited: details.late_orders.reduce((s, o) => s + o.credited, 0),
      payments: details.late_orders.reduce((s, o) => s + o.payments, 0),
    }),
    [details.late_orders],
  );

  return (
    <>
      <div className="bonus-slide bonus-slide--manager">
        <div className="bonus-slide-block">
          <div className="bonus-slide-heading">
            Показатели месяца <span className="admin-hint">({details.workshop_labels.join(", ")})</span>
          </div>
          <table className="bonus-mini">
            <tbody>
              <tr>
                <td>Выручка общая</td>
                <td>{rub(details.revenue)}</td>
              </tr>
              <tr>
                <td>Выручка без оплаты</td>
                <td>{rub(details.unpaid)}</td>
              </tr>
              <tr>
                <td>Выручка оплаченная (на {asOf})</td>
                <td>{rub(details.paid)}</td>
              </tr>
              <tr>
                <td>Расходы</td>
                <td>{rub(details.expenses)}</td>
              </tr>
              <tr>
                <td>Чистая прибыль</td>
                <td>{rub(details.profit)}</td>
              </tr>
              <tr className="bonus-mini-total">
                <td>Денежная прибыль</td>
                <td>{rub(details.cash_profit)}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="bonus-slide-block">
          <div className="bonus-slide-heading">Доначислено оплат прошлых месяцев</div>
          <table className="bonus-mini">
            <thead>
              <tr>
                <th>Месяц ЗН</th>
                <th>Получено</th>
                <th>%</th>
                <th>Зачтено</th>
              </tr>
            </thead>
            <tbody>
              {details.late_by_lag.map((row) => (
                <tr key={row.lag}>
                  <td>{row.month_name}</td>
                  <td>{num(row.received)}</td>
                  <td>{percent(row.coef)}</td>
                  <td>{num(row.credited)}</td>
                </tr>
              ))}
              <tr className="bonus-mini-total">
                <td>Итого</td>
                <td>{num(details.late_received)}</td>
                <td />
                <td>{num(details.late_credited)}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="bonus-slide-block">
          <div className="bonus-slide-heading">Расчёт бонуса</div>
          <table className="bonus-mini">
            <tbody>
              <tr>
                <td>Денежная прибыль</td>
                <td>{rub(details.cash_profit)}</td>
              </tr>
              <tr>
                <td>+ Доначислено оплат</td>
                <td>{rub(details.late_credited)}</td>
              </tr>
              <tr className="bonus-mini-total">
                <td>База бонуса</td>
                <td>{rub(details.base)}</td>
              </tr>
              <tr>
                <td>Бонус ({details.rate.toLocaleString("ru-RU")}% от базы)</td>
                <td>
                  <strong>{rub(details.bonus)}</strong>
                </td>
              </tr>
            </tbody>
          </table>
          {details.base < 0 && <div className="admin-hint">База отрицательная: бонус 0, минус не переносится</div>}
        </div>

        <div className="bonus-slide-income">
          <div>
            <div className="admin-hint">Фиксированная часть оклада</div>
            <div className="bonus-slide-value">{rub(details.salary)}</div>
          </div>
          <div className="bonus-slide-op">+</div>
          <div>
            <div className="admin-hint">Рассчитанный бонус</div>
            <div className="bonus-slide-value">{rub(details.bonus)}</div>
          </div>
          <div className="bonus-slide-op">=</div>
          <div>
            <div className="admin-hint">Общий доход</div>
            <div className="bonus-slide-value bonus-slide-value--total">{rub(details.total)}</div>
          </div>
        </div>
      </div>

      <div className="bonus-sheet">
        <div className="bonus-sheet-head">
          <div className="admin-tabs">
            <button
              type="button"
              className={tab === "orders" ? "admin-tab admin-tab--on" : "admin-tab"}
              onClick={() => setTab("orders")}
            >
              ЗН месяца <span className="insurance-count">{details.orders.length}</span>
            </button>
            <button
              type="button"
              className={tab === "late" ? "admin-tab admin-tab--on" : "admin-tab"}
              onClick={() => setTab("late")}
            >
              Оплаты прошлых месяцев <span className="insurance-count">{details.late_orders.length}</span>
            </button>
          </div>
          <span className="admin-hint">
            {tab === "orders"
              ? `ЗН, закрытые в ${details.month_name.toLowerCase()} ${details.year}; оплаты - на ${asOf}`
              : `Оплаты, пришедшие в ${details.month_name.toLowerCase()} ${details.year} по ЗН прошлых месяцев`}
          </span>
        </div>
        <div className="insurance-scroll bonus-sheet-scroll">
          {tab === "orders" ? (
            <table className="budget-table insurance-table bonus-manager-table">
              <thead>
                <tr>
                  <th>№ заказ-наряда</th>
                  <th>Тип</th>
                  <th>Плательщик</th>
                  <th>Сумма ЗН</th>
                  <th>Кол-во оплат</th>
                  <th>Оплачено</th>
                  <th>Неоплачено</th>
                </tr>
              </thead>
              <tbody>
                <tr className="bonus-total-row">
                  <td>Итого: {details.orders.length}</td>
                  <td />
                  <td />
                  <td className="insurance-num">{num(ordersTotal.amount)}</td>
                  <td className="insurance-num">{ordersTotal.payments}</td>
                  <td className="insurance-num">{num(ordersTotal.paid)}</td>
                  <td className="insurance-num">{num(ordersTotal.unpaid)}</td>
                </tr>
                {details.orders.map((o) => (
                  <tr key={`${o.kind}-${o.number}`} className={o.unpaid > 0 ? "insurance-row--red" : undefined}>
                    <td>
                      <OrderLink id={o.id} number={o.number} />
                    </td>
                    <td>{KIND[o.kind]}</td>
                    <td>{o.payer ?? ""}</td>
                    <td className="insurance-num">{num(o.amount)}</td>
                    <td className="insurance-num">{o.payments}</td>
                    <td className="insurance-num">{num(o.paid)}</td>
                    <td className="insurance-num">{num(o.unpaid)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : details.late_orders.length === 0 ? (
            <p className="admin-hint">В этом месяце оплат по ЗН прошлых месяцев не было.</p>
          ) : (
            <table className="budget-table insurance-table bonus-manager-table">
              <thead>
                <tr>
                  <th>№ заказ-наряда</th>
                  <th>Тип</th>
                  <th>Плательщик</th>
                  <th>ЗН закрыт</th>
                  <th>Сумма ЗН</th>
                  <th>Кол-во оплат</th>
                  <th>Получено</th>
                  <th>%</th>
                  <th>Зачтено</th>
                </tr>
              </thead>
              <tbody>
                <tr className="bonus-total-row">
                  <td>Итого: {details.late_orders.length}</td>
                  <td />
                  <td />
                  <td />
                  <td />
                  <td className="insurance-num">{lateTotal.payments}</td>
                  <td className="insurance-num">{num(lateTotal.received)}</td>
                  <td />
                  <td className="insurance-num">{num(lateTotal.credited)}</td>
                </tr>
                {details.late_orders.map((o) => (
                  <tr key={`${o.kind}-${o.number}`}>
                    <td>
                      <OrderLink id={o.id} number={o.number} />
                    </td>
                    <td>{KIND[o.kind]}</td>
                    <td>{o.payer ?? ""}</td>
                    <td>{o.closed_month}</td>
                    <td className="insurance-num">{num(o.amount)}</td>
                    <td className="insurance-num">{o.payments}</td>
                    <td className="insurance-num">{num(o.received)}</td>
                    <td className="insurance-num">{percent(o.coef)}</td>
                    <td className="insurance-num">{num(o.credited)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
