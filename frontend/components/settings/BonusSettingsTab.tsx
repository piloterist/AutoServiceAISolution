"use client";

import { useCallback, useEffect, useState } from "react";

import type { BonusCalcConfig, BonusCalcGroupKey } from "@/lib/backend-api";

const GROUPS: { key: BonusCalcGroupKey; label: string }[] = [
  { key: "manager", label: "Управляющий" },
  { key: "insurance", label: "Страховщик" },
  { key: "receptionist", label: "Приемщики" },
];

type TierForm = { to: string; rate: string };

const fmt = (value: number) => value.toLocaleString("ru-RU", { maximumFractionDigits: 2 });

/** Настройки -> Расчеты бонусов (product ask, 2026-12-25): параметры расчёта по закладкам. Для
 * «Страховщика» настраиваются ступени прогрессивной шкалы (до какой суммы, какой процент) и
 * фиксированная часть оклада; они используются при «Рассчитать бонус» (Финансы -> Расчет бонусов).
 * У «Управляющего» и «Приемщиков» настроек пока нет - алгоритм не задан. */
export function BonusSettingsTab() {
  const [group, setGroup] = useState<BonusCalcGroupKey>("insurance");
  const [salary, setSalary] = useState("");
  const [tiers, setTiers] = useState<TierForm[]>([]);
  const [hasConfig, setHasConfig] = useState(true);
  // «Управляющий»: процент от базы, % зачёта оплат прошлых месяцев по давности, цеха расчёта
  const [rate, setRate] = useState("");
  const [lateCoefs, setLateCoefs] = useState<string[]>([]);
  const [workshopOptions, setWorkshopOptions] = useState<{ id: string; label: string }[]>([]);
  const [workshopIds, setWorkshopIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const apply = (config: BonusCalcConfig | null) => {
    setHasConfig(config !== null);
    if (!config) return;
    setSalary(String(config.salary));
    setRate(config.rate === undefined ? "" : String(config.rate));
    setLateCoefs((config.late_coefs ?? []).map(String));
    setWorkshopIds(config.workshops ?? []);
    setTiers((config.tiers ?? []).map((t) => ({ to: t.to === null ? "" : String(t.to), rate: String(t.rate) })));
  };

  const load = useCallback((key: BonusCalcGroupKey) => {
    setLoading(true);
    setError(null);
    setSaved(false);
    fetch(`/api/admin/bonus-settings/${key}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        setWorkshopOptions((body.workshop_options as { id: string; label: string }[] | null) ?? []);
        apply(body.config as BonusCalcConfig | null);
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить настройки"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => load(group), [group, load]);

  const num = (text: string) => Number(text.replace(/\s/g, "").replace(",", "."));

  const save = async () => {
    setError(null);
    setSaved(false);
    const salaryValue = num(salary);
    if (salary.trim() === "" || Number.isNaN(salaryValue)) return setError("Фиксированная часть оклада: введите число");
    if (group === "manager") {
      const rateValue = num(rate);
      if (rate.trim() === "" || Number.isNaN(rateValue)) return setError("Процент от базы: введите число");
      const coefs = lateCoefs.map(num);
      if (coefs.some((c) => Number.isNaN(c))) return setError("Коэффициенты доначисления: введите числа");
      setSaving(true);
      try {
        const res = await fetch(`/api/admin/bonus-settings/${group}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            salary: salaryValue,
            rate: rateValue,
            late_coefs: coefs,
            workshops: workshopIds.length > 0 ? workshopIds : null,
          }),
        });
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        apply(body.config as BonusCalcConfig);
        setSaved(true);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Не удалось сохранить");
      } finally {
        setSaving(false);
      }
      return;
    }
    const config: BonusCalcConfig = {
      salary: salaryValue,
      tiers: tiers.map((t, index) => ({
        to: index === tiers.length - 1 ? null : num(t.to),
        rate: num(t.rate),
      })),
    };
    for (const [index, tier] of (config.tiers ?? []).entries()) {
      if (Number.isNaN(tier.rate)) return setError(`Ступень ${index + 1}: введите процент`);
      if (tier.to !== null && Number.isNaN(tier.to)) return setError(`Ступень ${index + 1}: введите верхнюю границу`);
    }
    setSaving(true);
    try {
      const res = await fetch(`/api/admin/bonus-settings/${group}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(config),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      apply(body.config as BonusCalcConfig);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить");
    } finally {
      setSaving(false);
    }
  };

  const setTier = (index: number, patch: Partial<TierForm>) =>
    setTiers((prev) => prev.map((t, i) => (i === index ? { ...t, ...patch } : t)));

  // «от» каждой ступени - верхняя граница предыдущей (по введённым значениям)
  const lowerOf = (index: number) => {
    if (index === 0) return 0;
    const v = num(tiers[index - 1].to);
    return Number.isNaN(v) ? null : v;
  };

  return (
    <div className="card">
      <div className="admin-tabs planner-workshop-type-tabs">
        {GROUPS.map((g) => (
          <button
            key={g.key}
            type="button"
            className={g.key === group ? "admin-tab admin-tab--on" : "admin-tab"}
            onClick={() => setGroup(g.key)}
          >
            {g.label}
          </button>
        ))}
      </div>

      {loading && <p className="admin-hint">Загрузка…</p>}

      {!loading && !hasConfig && (
        <p className="admin-hint">
          Для этой закладки настроек пока нет: алгоритм расчёта ещё не задан. Параметры появятся здесь, когда он будет
          определён.
        </p>
      )}

      {!loading && hasConfig && group === "manager" && (
        <div className="admin-form bonus-settings">
          <h3>Бонус управляющего</h3>
          <p className="settings-description">
            Бонус = процент от базы. База = денежная прибыль месяца (выручка − расходы − неоплаченная выручка на конец
            месяца) + оплаты, пришедшие в месяц расчёта по ЗН прошлых месяцев, с коэффициентом по давности. Если база
            отрицательная, бонус 0.
          </p>
          <label className="admin-field">
            <span>Фиксированная часть оклада, ₽</span>
            <input type="text" inputMode="decimal" value={salary} onChange={(e) => setSalary(e.target.value)} />
          </label>
          <label className="admin-field">
            <span>Процент от базы, %</span>
            <input type="text" inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} />
          </label>
          <h3>Зачёт поздних оплат</h3>
          <p className="settings-description">
            Какой процент оплаты засчитывается, если она пришла в 1-й, 2-й, 3-й... месяц после закрытия ЗН (в
            следующем месяце - 100%). Позже последнего месяца - 0%.
          </p>
          <table className="data-table admin-data-table">
            <thead>
              <tr>
                <th>Оплата пришла</th>
                <th>Засчитывается, %</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {lateCoefs.map((value, index) => (
                <tr key={index}>
                  <td>{index === 0 ? "в следующем месяце" : `через ${index} мес. после следующего`}</td>
                  <td>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={value}
                      onChange={(e) => setLateCoefs((prev) => prev.map((v, i) => (i === index ? e.target.value : v)))}
                    />
                  </td>
                  <td>
                    <button
                      type="button"
                      className="admin-btn"
                      onClick={() => setLateCoefs((prev) => prev.filter((_, i) => i !== index))}
                    >
                      Удалить
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            <button type="button" className="admin-btn" onClick={() => setLateCoefs((prev) => [...prev, "0"])}>
              Добавить месяц
            </button>
          </p>
          <h3>Цеха расчёта</h3>
          <p className="settings-description">Если ничего не отмечено - Каховка: кузовной и слесарный.</p>
          <div>
            {workshopOptions.map((w) => (
              <label key={w.id} className="settings-checkbox">
                <input
                  type="checkbox"
                  checked={workshopIds.includes(w.id)}
                  onChange={(e) =>
                    setWorkshopIds((prev) => (e.target.checked ? [...prev, w.id] : prev.filter((id) => id !== w.id)))
                  }
                />
                {w.label}
              </label>
            ))}
          </div>
          {error && <p className="admin-form-error">{error}</p>}
          {saved && <p className="admin-hint">Сохранено. Новые значения применяются к следующим расчётам.</p>}
          <div className="admin-form-actions">
            <button type="button" className="admin-btn admin-btn-primary" onClick={save} disabled={saving}>
              {saving ? "Сохранение…" : "Сохранить"}
            </button>
          </div>
        </div>
      )}

      {!loading && hasConfig && group !== "manager" && (
        <div className="admin-form bonus-settings">
          <h3>Шкала бонуса (прогрессивная)</h3>
          <p className="settings-description">
            Бонус считается по ступеням от суммы прибыли (базы бонуса): часть суммы в каждом диапазоне умножается на
            процент ступени, результаты складываются. Последняя ступень без верхней границы.
          </p>
          <table className="data-table admin-data-table">
            <thead>
              <tr>
                <th>От, ₽</th>
                <th>До, ₽</th>
                <th>Процент, %</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {tiers.map((tier, index) => {
                const last = index === tiers.length - 1;
                const lower = lowerOf(index);
                return (
                  <tr key={index}>
                    <td>{lower === null ? "—" : fmt(lower)}</td>
                    <td>
                      {last ? (
                        <span className="admin-hint">и выше</span>
                      ) : (
                        <input
                          type="text"
                          inputMode="decimal"
                          value={tier.to}
                          onChange={(e) => setTier(index, { to: e.target.value })}
                        />
                      )}
                    </td>
                    <td>
                      <input
                        type="text"
                        inputMode="decimal"
                        value={tier.rate}
                        onChange={(e) => setTier(index, { rate: e.target.value })}
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="admin-btn"
                        disabled={tiers.length <= 1}
                        onClick={() => setTiers((prev) => prev.filter((_, i) => i !== index))}
                      >
                        Удалить
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p>
            <button
              type="button"
              className="admin-btn"
              onClick={() =>
                setTiers((prev) => {
                  // новая ступень вставляется перед последней («и выше»)
                  const next = [...prev];
                  next.splice(Math.max(prev.length - 1, 0), 0, { to: "", rate: "" });
                  return next;
                })
              }
            >
              Добавить ступень
            </button>
          </p>

          <label className="admin-field">
            <span>Фиксированная часть оклада, ₽</span>
            <input type="text" inputMode="decimal" value={salary} onChange={(e) => setSalary(e.target.value)} />
          </label>

          {error && <p className="admin-form-error">{error}</p>}
          {saved && <p className="admin-hint">Сохранено. Новые значения применяются к следующим расчётам.</p>}
          <div className="admin-form-actions">
            <button type="button" className="admin-btn admin-btn-primary" onClick={save} disabled={saving}>
              {saving ? "Сохранение…" : "Сохранить"}
            </button>
          </div>
        </div>
      )}
      {!loading && !hasConfig && error && <p className="admin-form-error">{error}</p>}
    </div>
  );
}
