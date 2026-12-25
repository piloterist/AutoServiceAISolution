"use client";

import type { BonusCalcConfig, BonusCalcDetails } from "@/lib/backend-api";

const rub = (value: number | null | undefined) =>
  value === null || value === undefined
    ? "—"
    : `${value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ₽`;

const number0 = (value: number) => value.toLocaleString("ru-RU", { maximumFractionDigits: 0 });
const percent = (rate: number) => `${(rate * 100).toLocaleString("ru-RU", { maximumFractionDigits: 2 })}%`;

/** Форма расчёта бонуса «Страховщика» по образцу слайда: шкала, сумма прибыли (база бонуса), бонус,
 * расшифровка, фиксированная часть оклада и общий ежемесячный доход. Без `details` - пустая форма,
 * с `details` - значения на момент расчёта (в версии они не меняются). */
export function BonusSlideForm({
  details,
  config,
}: {
  details: BonusCalcDetails | null;
  /** Текущие настройки шкалы (Настройки -> Расчеты бонусов): показываются, пока расчёта ещё нет. */
  config?: BonusCalcConfig | null;
}) {
  // Ступени: в версии - как были на момент расчёта, до расчёта - из текущих настроек.
  const tiers: { from: number; to: number | null; rate: number }[] = details
    ? details.tiers
    : (() => {
        let lower = 0;
        return (config?.tiers ?? []).map((t) => {
          const tier = { from: lower, to: t.to, rate: t.rate / 100 };
          if (t.to !== null) lower = t.to;
          return tier;
        });
      })();
  const tierTitle = (tier: { from: number; to: number | null }) =>
    tier.to === null ? `свыше ${number0(tier.from)} ₽` : `${number0(tier.from)} — ${number0(tier.to)} ₽`;
  return (
    <div className="bonus-slide">
      <div className="bonus-slide-col bonus-slide-intro">
      <div className="bonus-slide-title">Расчет ежемесячного дохода</div>
      <div className="admin-hint">Бонус считается по прогрессивной шкале, затем складывается с фиксированной частью оклада</div>

      <div className="bonus-tiers" style={{ gridTemplateColumns: `repeat(${Math.max(tiers.length, 1)}, 1fr)` }}>
        {tiers.map((tier, index) => (
          <div key={index} className="bonus-tier">
            <div className="admin-hint">{tierTitle(tier)}</div>
            <div className="bonus-tier-rate">{percent(tier.rate)}</div>
          </div>
        ))}
      </div>
      </div>

      <div className="bonus-slide-block">
        <div className="bonus-slide-heading">Пример расчета</div>
        <div className="bonus-slide-pair">
          <div>
            <div className="admin-hint">Сумма прибыли</div>
            <div className="bonus-slide-value">{rub(details?.base)}</div>
            <div className="admin-hint">база бонуса: «Бонусный фонд» листа «Прибыльность»</div>
          </div>
          <div>
            <div className="admin-hint">Бонус</div>
            <div className="bonus-slide-value">{rub(details?.bonus)}</div>
          </div>
        </div>
      </div>

      <div className="bonus-slide-block">
        <div className="bonus-slide-heading">Расшифровка бонуса</div>
        {details ? (
          <div className="bonus-breakdown">
            {details.tiers.map((tier, index) => (
              <div key={index}>
                {number0(tier.part)} x {percent(tier.rate)} = {rub(tier.amount)}
              </div>
            ))}
            <div className="bonus-breakdown-total">Бонус = {rub(details.bonus)}</div>
          </div>
        ) : (
          <div className="admin-hint">Появится после расчёта</div>
        )}
      </div>

      <div className="bonus-slide-income">
        <div>
          <div className="admin-hint">Фиксированная часть оклада</div>
          <div className="bonus-slide-value">{rub(details?.salary ?? config?.salary)}</div>
        </div>
        <div className="bonus-slide-op">+</div>
        <div>
          <div className="admin-hint">Рассчитанный бонус</div>
          <div className="bonus-slide-value">{rub(details?.bonus)}</div>
        </div>
        <div className="bonus-slide-op">=</div>
        <div>
          <div className="admin-hint">Общий ежемесячный доход</div>
          <div className="bonus-slide-value bonus-slide-value--total">{rub(details?.total)}</div>
        </div>
      </div>
    </div>
  );
}
