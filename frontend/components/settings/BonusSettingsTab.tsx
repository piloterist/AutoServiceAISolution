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
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const apply = (config: BonusCalcConfig | null) => {
    setHasConfig(config !== null);
    if (!config) return;
    setSalary(String(config.salary));
    setTiers(config.tiers.map((t) => ({ to: t.to === null ? "" : String(t.to), rate: String(t.rate) })));
  };

  const load = useCallback((key: BonusCalcGroupKey) => {
    setLoading(true);
    setError(null);
    setSaved(false);
    fetch(`/api/admin/bonus-settings/${key}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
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
    const config: BonusCalcConfig = {
      salary: salaryValue,
      tiers: tiers.map((t, index) => ({
        to: index === tiers.length - 1 ? null : num(t.to),
        rate: num(t.rate),
      })),
    };
    for (const [index, tier] of config.tiers.entries()) {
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

      {!loading && hasConfig && (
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
