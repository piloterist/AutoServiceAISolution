"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { AdminModal } from "@/components/settings/AdminModal";
import { BonusCalculator } from "@/components/budget/BonusCalculator";
import { BonusManagerForm } from "./BonusManagerForm";
import { BonusSheetSnapshot } from "./BonusSheetSnapshot";
import { BonusSlideForm } from "./BonusSlideForm";
import type {
  BonusCalcConfig,
  BonusCalcDetail,
  BonusCalcDetails,
  BonusCalcGroupKey,
  BonusCalcRow,
  ManagerBonusDetails,
} from "@/lib/backend-api";

const GROUPS: { key: BonusCalcGroupKey; label: string }[] = [
  { key: "manager", label: "Управляющий" },
  { key: "insurance", label: "Страховщик" },
  { key: "receptionist", label: "Приемщики" },
];

const MONTHS = [
  "Январь",
  "Февраль",
  "Март",
  "Апрель",
  "Май",
  "Июнь",
  "Июль",
  "Август",
  "Сентябрь",
  "Октябрь",
  "Ноябрь",
  "Декабрь",
];

const money = (value: number | null) =>
  value === null || value === undefined
    ? "—"
    : value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const dateTime = (iso: string) =>
  new Date(iso).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

/** Прошлый месяц (по умолчанию в окне «Рассчитать бонус»). */
function previousMonth(): { year: number; month: number } {
  const now = new Date();
  return now.getMonth() === 0
    ? { year: now.getFullYear() - 1, month: 12 }
    : { year: now.getFullYear(), month: now.getMonth() };
}

type Period = { key: string; latest: BonusCalcRow; older: BonusCalcRow[] };

/** Финансы -> Расчет бонусов (product ask, 2026-12-25). Три закладки (Управляющий / Страховщик /
 * Приемщики), в каждой список расчётов по месяцам: свежая версия строкой, предыдущие версии
 * раскрываются по клику. «Рассчитать бонус» создаёт новую версию за выбранный месяц, «Показать расчет»
 * открывает слепок цифр и формулы, «Утвердить» ставит «Выплачено». */
export function BonusCalcView({
  isAdmin = false,
  allowedGroups,
  canApprove = true,
}: {
  isAdmin?: boolean;
  /** «Утвердить» (отметка «Выплачено»): только при доступе к листу «Финансы». Роль, которой открыт один
   * «Расчет бонусов», видит кнопку неактивной. */
  canApprove?: boolean;
  /** Закладки, видимые роли; без значения - все три. */
  allowedGroups?: BonusCalcGroupKey[];
}) {
  const visibleGroups = GROUPS.filter((g) => !allowedGroups || allowedGroups.includes(g.key));
  const [group, setGroup] = useState<BonusCalcGroupKey>(visibleGroups[0]?.key ?? "manager");
  const [rows, setRows] = useState<BonusCalcRow[]>([]);
  const [config, setConfig] = useState<BonusCalcConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  const [calcOpen, setCalcOpen] = useState(false);
  const [calculatorOpen, setCalculatorOpen] = useState(false);
  const [calcYear, setCalcYear] = useState(() => previousMonth().year);
  const [calcMonth, setCalcMonth] = useState(() => previousMonth().month);
  const [calculating, setCalculating] = useState(false);
  // «Страховщик»: «Рассчитать» показывает результат в форме (слайд) и строки листа «Прибыльность» с галкой
  // «Исключить»; версия создаётся только по «Сохранить».
  const [preview, setPreview] = useState<BonusCalcDetails | ManagerBonusDetails | null>(null);
  // «Страховщик» и «Управляющий» считаются в большой форме с предпросмотром; у остальных - простой ОК.
  const hasForm = group === "insurance" || group === "manager";

  const [detail, setDetail] = useState<BonusCalcDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  // Админ: «Удалить» версию (и утверждённую) - после подтверждения в окне
  const [deleteTarget, setDeleteTarget] = useState<BonusCalcRow | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback((key: BonusCalcGroupKey) => {
    setLoading(true);
    setError(null);
    fetch(`/api/bonus-calc/groups/${key}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        setRows(body.rows as BonusCalcRow[]);
        setConfig((body.config as BonusCalcConfig | null) ?? null);
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить расчёты"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    setExpanded(new Set());
    load(group);
  }, [group, load]);

  const periods: Period[] = useMemo(() => {
    const byPeriod = new Map<string, BonusCalcRow[]>();
    for (const row of rows) {
      const key = `${row.year}-${row.month}`;
      byPeriod.set(key, [...(byPeriod.get(key) ?? []), row]);
    }
    // rows приходят от свежих периодов к старым, внутри периода - старшая версия первой
    return [...byPeriod.entries()].map(([key, list]) => ({ key, latest: list[0], older: list.slice(1) }));
  }, [rows]);

  const toggle = (key: string) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const runPreview = async (excluded: number[]) => {
    setCalculating(true);
    setError(null);
    try {
      const res = await fetch(`/api/bonus-calc/groups/${group}/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ year: calcYear, month: calcMonth, excluded }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      setPreview(body as BonusCalcDetails | ManagerBonusDetails);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось выполнить расчёт");
    } finally {
      setCalculating(false);
    }
  };

  const toggleExcluded = (block: number) => {
    if (!preview || preview.kind !== "progressive" || calculating) return;
    const next = preview.excluded.includes(block)
      ? preview.excluded.filter((n) => n !== block)
      : [...preview.excluded, block];
    void runPreview(next);
  };

  /** «Сохранить» (Страховщик) и «ОК» (остальные закладки): создаёт версию расчёта и закрывает окно. */
  const runCalculation = async () => {
    setCalculating(true);
    setError(null);
    try {
      const res = await fetch(`/api/bonus-calc/groups/${group}/calculate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          year: calcYear,
          month: calcMonth,
          excluded: preview?.kind === "progressive" ? preview.excluded : [],
          signature: preview?.kind === "progressive" ? preview.signature : undefined,
        }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      setCalcOpen(false);
      setPreview(null);
      load(group);
    } catch (err) {
      // устаревшие данные листа: окно остаётся открытым, кнопка снова «Рассчитать»
      const message = err instanceof Error ? err.message : "Не удалось сохранить расчёт";
      setError(message);
      if (message.includes("изменились")) setPreview(null);
    } finally {
      setCalculating(false);
    }
  };

  const showDetail = async (id: string) => {
    setDetailLoading(true);
    setDetail(null);
    try {
      const res = await fetch(`/api/bonus-calc/items/${id}`, { cache: "no-store" });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      setDetail(body as BonusCalcDetail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось открыть расчёт");
    } finally {
      setDetailLoading(false);
    }
  };

  const approve = async (id: string) => {
    setApprovingId(id);
    setError(null);
    try {
      const res = await fetch(`/api/bonus-calc/items/${id}/approve`, { method: "POST" });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      setRows((prev) => prev.map((r) => (r.id === id ? (body as BonusCalcRow) : r)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось утвердить");
    } finally {
      setApprovingId(null);
    }
  };

  const deleteVersion = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    setError(null);
    try {
      const res = await fetch(`/api/bonus-calc/items/${deleteTarget.id}`, { method: "DELETE" });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.error ?? `HTTP ${res.status}`);
      }
      setDeleteTarget(null);
      load(group);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось удалить");
      setDeleteTarget(null);
    } finally {
      setDeleting(false);
    }
  };

  const renderRow = (row: BonusCalcRow, opts: { history?: boolean; periodKey?: string; hasHistory?: boolean }) => (
    <tr
      key={row.id}
      className={[
        opts.history ? "bonus-calc-history" : "bonus-calc-row",
        opts.hasHistory ? "bonus-calc-row--expandable" : "",
      ]
        .filter(Boolean)
        .join(" ")}
      onClick={opts.periodKey && opts.hasHistory ? () => toggle(opts.periodKey as string) : undefined}
    >
      <td>{row.year}</td>
      <td>
        {opts.hasHistory ? (expanded.has(opts.periodKey as string) ? "▾ " : "▸ ") : ""}
        {row.month_name}
      </td>
      <td className="bonus-calc-num">{money(row.bonus_fund)}</td>
      <td className="bonus-calc-num">{money(row.bonus)}</td>
      <td>{row.version}</td>
      <td>
        {dateTime(row.calculated_at)}
        {row.calculated_by ? <span className="admin-hint"> · {row.calculated_by}</span> : null}
      </td>
      <td>
        <input
          type="checkbox"
          checked={row.paid}
          readOnly
          disabled
          title={row.paid && row.paid_at ? `Выплачено ${dateTime(row.paid_at)}${row.paid_by ? `, ${row.paid_by}` : ""}` : undefined}
          aria-label="Выплачено"
        />
      </td>
      <td className="bonus-calc-actions" onClick={(event) => event.stopPropagation()}>
        <button type="button" className="admin-btn" onClick={() => showDetail(row.id)}>
          Показать расчет
        </button>{" "}
        <button
          type="button"
          className="admin-btn admin-btn-primary"
          disabled={!canApprove || row.paid || approvingId === row.id}
          title={canApprove ? undefined : "Утверждать расчёты можно при доступе к листу «Финансы»"}
          onClick={() => approve(row.id)}
        >
          Утвердить
        </button>
        {isAdmin && (
          <>
            {" "}
            <button type="button" className="admin-btn admin-btn-danger" onClick={() => setDeleteTarget(row)}>
              Удалить
            </button>
          </>
        )}
      </td>
    </tr>
  );

  return (
    <div className="card budget-card">
      <div className="admin-tabs planner-workshop-type-tabs">
        {visibleGroups.map((g) => (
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

      <div className="budget-toolbar">
        <button
          type="button"
          className="admin-btn admin-btn-primary"
          onClick={() => {
            const prev = previousMonth();
            setCalcYear(prev.year);
            setCalcMonth(prev.month);
            setPreview(null);
            setCalcOpen(true);
          }}
        >
          Рассчитать бонус
        </button>
        {group === "manager" && (
          <button type="button" className="admin-btn" onClick={() => setCalculatorOpen(true)}>
            Калькулятор
          </button>
        )}
        {loading && <span className="admin-hint">Загрузка…</span>}
      </div>

      {error && <p className="admin-form-error">{error}</p>}

      <table className="data-table admin-data-table bonus-calc-table">
        <thead>
          <tr>
            <th>Год</th>
            <th>Месяц</th>
            <th>Бонусный фонд</th>
            <th>Бонус</th>
            <th>Версия</th>
            <th>Дата и время</th>
            <th>Выплачено</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {periods.flatMap((p) => [
            renderRow(p.latest, { periodKey: p.key, hasHistory: p.older.length > 0 }),
            ...(expanded.has(p.key) ? p.older.map((row) => renderRow(row, { history: true })) : []),
          ])}
          {!loading && periods.length === 0 && (
            <tr>
              <td colSpan={8} className="admin-empty-row">
                Расчётов пока нет. Нажмите «Рассчитать бонус».
              </td>
            </tr>
          )}
        </tbody>
      </table>

      <AdminModal
        open={calculatorOpen}
        wide
        className="bonus-calc-modal"
        title="Калькулятор бонуса: Управляющий"
        onClose={() => setCalculatorOpen(false)}
        headerActions={
          <button type="button" className="admin-btn" onClick={() => setCalculatorOpen(false)}>
            Закрыть
          </button>
        }
      >
        {calculatorOpen && <BonusCalculator onClose={() => setCalculatorOpen(false)} />}
      </AdminModal>

      <AdminModal
        open={calcOpen}
        wide={hasForm}
        className={hasForm ? "bonus-calc-modal" : undefined}
        title={hasForm ? `Рассчитать бонус: ${GROUPS.find((g) => g.key === group)?.label}` : "Рассчитать бонус"}
        onClose={() => setCalcOpen(false)}
      >
        <div className="bonus-calc-layout">
        <div className="admin-form">
          <label className="admin-field">
            <span>Год</span>
            <input
              type="number"
              min={2020}
              max={2100}
              value={calcYear}
              onChange={(event) => {
                setCalcYear(Number(event.target.value));
                setPreview(null);
              }}
            />
          </label>
          <label className="admin-field">
            <span>Месяц</span>
            <select
              value={calcMonth}
              onChange={(event) => {
                setCalcMonth(Number(event.target.value));
                setPreview(null);
              }}
            >
              {MONTHS.map((name, index) => (
                <option key={name} value={index + 1}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <p className="settings-description">
            Расчёт «{GROUPS.find((g) => g.key === group)?.label}» за выбранный месяц создаст новую версию строки
            (первую, если за этот месяц расчёта ещё не было).
          </p>
        </div>
        {group === "manager" && (
          <>
            {error && <p className="admin-form-error">{error}</p>}
            {preview?.kind === "manager" && <BonusManagerForm details={preview} />}
          </>
        )}
        {group === "insurance" && (
          <>
            {error && <p className="admin-form-error">{error}</p>}
            <BonusSlideForm details={preview?.kind === "progressive" ? preview : null} config={config} />
            {preview?.kind === "progressive" && (
              <>
                <p className="admin-hint">
                  Строки листа «Прибыльность» за {preview.month_name} {preview.year}. Отметьте «Исключить» - блок станет
                  серым и не войдёт в расчёт. Версия создаётся по кнопке «Сохранить».
                </p>
                <BonusSheetSnapshot
                  sheet={preview.sheet}
                  year={preview.year}
                  monthName={preview.month_name}
                  excluded={preview.excluded}
                  onToggle={toggleExcluded}
                />
              </>
            )}
          </>
        )}
        </div>
        <div className="admin-form-actions">
          <span className="admin-form-actions-spacer" />
          <button type="button" className="admin-btn" onClick={() => setCalcOpen(false)} disabled={calculating}>
            {hasForm ? "Закрыть" : "Отмена"}
          </button>
          <button
            type="button"
            className="admin-btn admin-btn-primary"
            onClick={hasForm && !preview ? () => void runPreview([]) : runCalculation}
            disabled={calculating}
          >
            {calculating ? "Расчёт…" : !hasForm ? "ОК" : preview ? "Сохранить" : "Рассчитать"}
          </button>
        </div>
      </AdminModal>

      <AdminModal
        open={deleteTarget !== null}
        title="Удалить версию расчёта?"
        onClose={() => setDeleteTarget(null)}
      >
        {deleteTarget && (
          <>
            <p>
              Будет удалена версия {deleteTarget.version} расчёта «{GROUPS.find((g) => g.key === deleteTarget.group_key)?.label}» за{" "}
              {deleteTarget.month_name} {deleteTarget.year}.
            </p>
            {deleteTarget.paid && (
              <p className="admin-form-error">
                Эта версия утверждена («Выплачено»). После удаления восстановить её будет нельзя, цифры придётся
                считать заново.
              </p>
            )}
            <div className="admin-form-actions">
              <span className="admin-form-actions-spacer" />
              <button type="button" className="admin-btn" onClick={() => setDeleteTarget(null)} disabled={deleting}>
                Отмена
              </button>
              <button type="button" className="admin-btn admin-btn-danger" onClick={() => void deleteVersion()} disabled={deleting}>
                {deleting ? "Удаление…" : "Удалить"}
              </button>
            </div>
          </>
        )}
      </AdminModal>

      <AdminModal
        open={detail !== null || detailLoading}
        wide
        className="bonus-calc-modal"
        title={
          detail
            ? `Расчет: ${GROUPS.find((g) => g.key === detail.group_key)?.label}, ${detail.month_name} ${detail.year}, версия ${detail.version}`
            : "Расчет"
        }
        onClose={() => {
          setDetail(null);
          setDetailLoading(false);
        }}
      >
        {detailLoading && <p className="admin-hint">Загрузка…</p>}
        {detail?.details?.kind === "manager" && (
          <div className="bonus-calc-detail">
            <BonusManagerForm details={detail.details} />
          </div>
        )}
        {detail?.details?.kind === "progressive" && (
          <div className="bonus-calc-detail">
            <BonusSlideForm details={detail.details} />
            <BonusSheetSnapshot
              sheet={detail.details.sheet}
              year={detail.year}
              monthName={detail.month_name}
              excluded={detail.details.excluded}
            />
          </div>
        )}
        {detail && !detail.details && (
          <div className="bonus-calc-detail">
            <h3>Исходные цифры (слепок на момент расчёта)</h3>
            <table className="data-table admin-data-table">
              <tbody>
                {detail.snapshot.map((item, index) => (
                  <tr key={index}>
                    <td>{item.title}</td>
                    <td className="bonus-calc-num">
                      {typeof item.value === "number" ? money(item.value) : (item.value ?? "—")}
                    </td>
                    <td className="admin-hint">{item.note ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <h3>Формулы и расчёт</h3>
            <table className="data-table admin-data-table">
              <thead>
                <tr>
                  <th>Показатель</th>
                  <th>Формула</th>
                  <th>Подстановка</th>
                  <th>Результат</th>
                </tr>
              </thead>
              <tbody>
                {detail.formulas.map((item, index) => (
                  <tr key={index}>
                    <td>{item.title}</td>
                    <td>{item.formula}</td>
                    <td>{item.calc}</td>
                    <td className="bonus-calc-num">{item.result}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="admin-hint">
              Бонусный фонд {money(detail.bonus_fund)} · Бонус {money(detail.bonus)}
            </p>
          </div>
        )}
        <div className="admin-form-actions">
          <span className="admin-form-actions-spacer" />
          <button
            type="button"
            className="admin-btn"
            onClick={() => {
              setDetail(null);
              setDetailLoading(false);
            }}
          >
            Закрыть
          </button>
        </div>
      </AdminModal>
    </div>
  );
}
