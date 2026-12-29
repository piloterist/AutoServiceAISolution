"use client";

import { useState } from "react";

import { roleTabVisibilityApi } from "@/lib/admin-client";
import { USER_ROLES } from "@/lib/admin-constants";
import type { RoleTabVisibility } from "@/lib/backend-api";
import { NAV_TABS, type NavTabKey } from "@/lib/nav-tabs";

import { AdminModal } from "./AdminModal";

type FormState = {
  role: string;
  visibleTabs: NavTabKey[];
  allDepartments: boolean;
  cashCorrection: boolean;
  requestDisqualifyUnchecked: boolean;
  manualPayments: boolean;
  taskBoardEmployeeFilter: boolean;
  videoJobsManage: boolean;
  cashView: boolean;
  plannerAnyStatusOrders: boolean;
  bonusCalc: boolean;
  bonusCalcManager: boolean;
  bonusCalcInsurance: boolean;
  bonusCalcReceptionist: boolean;
  videoArchive: boolean;
};

function emptyForm(takenRoles: string[]): FormState {
  const firstFree = USER_ROLES.find((r) => !takenRoles.includes(r)) ?? USER_ROLES[0];
  return { role: firstFree, visibleTabs: NAV_TABS.map((t) => t.key),
    allDepartments: false,
    cashCorrection: false,
    requestDisqualifyUnchecked: false,
    manualPayments: false,
    taskBoardEmployeeFilter: false,
    videoJobsManage: false,
    cashView: true,
    plannerAnyStatusOrders: false,
    bonusCalc: false,
    bonusCalcManager: false,
    bonusCalcInsurance: false,
    bonusCalcReceptionist: false,
    videoArchive: false,
  };
}

function toForm(row: RoleTabVisibility): FormState {
  return {
    role: row.role,
    visibleTabs: row.visible_tabs as NavTabKey[],
    allDepartments: row.all_departments,
    cashCorrection: row.cash_correction,
    requestDisqualifyUnchecked: row.request_disqualify_unchecked,
    manualPayments: row.manual_payments,
    taskBoardEmployeeFilter: row.task_board_employee_filter,
    videoJobsManage: row.video_jobs_manage,
    cashView: row.cash_view,
    plannerAnyStatusOrders: row.planner_any_status_orders,
    bonusCalc: row.bonus_calc,
    bonusCalcManager: row.bonus_calc_manager,
    bonusCalcInsurance: row.bonus_calc_insurance,
    bonusCalcReceptionist: row.bonus_calc_receptionist,
    videoArchive: row.video_archive,
  };
}

/** Колонка «Расчет бонусов» в таблице прав: «Нет» или какие закладки открыты. */
function bonusSummary(row: RoleTabVisibility): string {
  if (!row.bonus_calc) return "Нет";
  const tabs = [
    row.bonus_calc_manager ? "Управляющий" : null,
    row.bonus_calc_insurance ? "Страховщик" : null,
    row.bonus_calc_receptionist ? "Мастер приемщик" : null,
  ].filter(Boolean);
  return tabs.length > 0 ? `Да: ${tabs.join(", ")}` : "Да, закладки не выбраны";
}

function tabLabels(keys: string[]): string {
  return NAV_TABS.filter((t) => keys.includes(t.key))
    .map((t) => t.label)
    .join(", ");
}

/** Settings → Пользователи → "Права доступа" - which top-nav tabs
 * (lib/nav-tabs.ts's NAV_TABS) each role can see, editable here instead of
 * hardcoded (see middleware.ts, Nav.tsx). /settings itself is deliberately
 * not one of the configurable tabs - always Admin-only, so this table can
 * never be edited into a state that locks every admin out of the page that
 * edits it. */
export function RoleTabVisibilityCard({ initialRows }: { initialRows: RoleTabVisibility[] }) {
  const [rows, setRows] = useState(initialRows);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [editing, setEditing] = useState<RoleTabVisibility | "new" | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm([]));
  const [error, setError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<RoleTabVisibility | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const selected = rows.find((r) => r.id === selectedId) ?? null;
  const toggleSelect = (row: RoleTabVisibility) => {
    setSelectedId((prev) => (prev === row.id ? null : row.id));
  };

  const openNew = () => {
    setForm(emptyForm(rows.map((r) => r.role)));
    setError(null);
    setEditing("new");
  };
  const openEdit = () => {
    if (!selected) return;
    setForm(toForm(selected));
    setError(null);
    setEditing(selected);
  };
  const close = () => setEditing(null);

  const toggleTab = (key: NavTabKey) => {
    setForm((prev) => ({
      ...prev,
      visibleTabs: prev.visibleTabs.includes(key)
        ? prev.visibleTabs.filter((k) => k !== key)
        : [...prev.visibleTabs, key],
    }));
  };

  const save = async () => {
    if (form.visibleTabs.length === 0) return setError("Отметьте хотя бы одну закладку");
    try {
      const payload = {
        role: form.role,
        visible_tabs: form.visibleTabs,
        all_departments: form.allDepartments,
        cash_correction: form.cashCorrection,
        request_disqualify_unchecked: form.requestDisqualifyUnchecked,
        manual_payments: form.manualPayments,
        task_board_employee_filter: form.taskBoardEmployeeFilter,
        video_jobs_manage: form.videoJobsManage,
        cash_view: form.cashView,
        planner_any_status_orders: form.plannerAnyStatusOrders,
        bonus_calc: form.bonusCalc,
        bonus_calc_manager: form.bonusCalc && form.bonusCalcManager,
        bonus_calc_insurance: form.bonusCalc && form.bonusCalcInsurance,
        bonus_calc_receptionist: form.bonusCalc && form.bonusCalcReceptionist,
        video_archive: form.videoArchive,
      };
      if (editing === "new") {
        const created = await roleTabVisibilityApi.create(payload);
        setRows((prev) => [...prev, created].sort((a, b) => a.role.localeCompare(b.role)));
      } else if (editing) {
        const updated = await roleTabVisibilityApi.update(editing.id, payload);
        setRows((prev) =>
          prev.map((r) => (r.id === updated.id ? updated : r)).sort((a, b) => a.role.localeCompare(b.role)),
        );
      }
      close();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить");
    }
  };

  const confirmDelete = async () => {
    if (!pendingDelete) return;
    try {
      await roleTabVisibilityApi.remove(pendingDelete.id);
      setRows((prev) => prev.filter((r) => r.id !== pendingDelete.id));
      setSelectedId(null);
      setPendingDelete(null);
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Не удалось удалить");
    }
  };

  return (
    <div className="card" style={{ marginTop: "1.5rem" }}>
      <div className="admin-toolbar">
        <h2 className="chart-title">Права доступа</h2>
        <div className="admin-toolbar-actions">
          <button type="button" className="admin-btn" disabled={!selected} onClick={openEdit}>
            Изменить
          </button>
          <button
            type="button"
            className="admin-btn admin-btn-danger"
            disabled={!selected}
            onClick={() => {
              setDeleteError(null);
              if (selected) setPendingDelete(selected);
            }}
          >
            Удалить
          </button>
          <button type="button" className="admin-btn admin-btn-primary" onClick={openNew}>
            + Добавить
          </button>
        </div>
      </div>

      <table className="data-table admin-data-table">
        <thead>
          <tr>
            <th>Роль</th>
            <th style={{ width: "58%" }}>Закладки</th>
            <th>Все подразделения</th>
            <th>Корректировка кассы</th>
            <th>Дисквалификация заявок без попыток</th>
            <th>Ручная оплата ЗН</th>
            <th>Сотрудник на доске задач</th>
            <th>Записи видеоконтроля</th>
            <th>Видеть кассу</th>
            <th>ЗН в любом статусе</th>
            <th>Расчет бонусов</th>
            <th>Видеоархив</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.id}
              className={row.id === selectedId ? "admin-row admin-row--selected" : "admin-row"}
              onClick={() => toggleSelect(row)}
            >
              <td>{row.role}</td>
              <td>{tabLabels(row.visible_tabs) || "—"}</td>
              <td>{row.all_departments ? "Да" : "Нет"}</td>
              <td>{row.cash_correction ? "Да" : "Нет"}</td>
              <td>{row.request_disqualify_unchecked ? "Да" : "Нет"}</td>
              <td>{row.manual_payments ? "Да" : "Нет"}</td>
              <td>{row.task_board_employee_filter ? "Да" : "Нет"}</td>
              <td>{row.video_jobs_manage ? "Да" : "Нет"}</td>
              <td>{row.cash_view ? "Да" : "Нет"}</td>
              <td>{row.planner_any_status_orders ? "Да" : "Нет"}</td>
              <td>{bonusSummary(row)}</td>
              <td>{row.video_archive ? "Да" : "Нет"}</td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={12} className="admin-empty-row">
                Для всех ролей действует видимость по умолчанию (все закладки)
              </td>
            </tr>
          )}
        </tbody>
      </table>

      <AdminModal
        open={editing !== null}
        title={editing === "new" ? "Новое правило доступа" : "Изменить правило доступа"}
        onClose={close}
      >
        <div className="admin-form-grid">
          <div className="admin-form-field">
            <label htmlFor="rtv-role">Роль</label>
            <select
              id="rtv-role"
              value={form.role}
              onChange={(e) => setForm((prev) => ({ ...prev, role: e.target.value }))}
            >
              {USER_ROLES.map((role) => (
                <option key={role} value={role}>
                  {role}
                </option>
              ))}
            </select>
          </div>

          <div className="admin-form-field">
            <label htmlFor="rtv-tabs">Закладки</label>
            <details id="rtv-tabs" className="admin-multiselect">
              <summary>
                {form.visibleTabs.length === NAV_TABS.length
                  ? "Все закладки"
                  : form.visibleTabs.length === 0
                    ? "Ничего не выбрано"
                    : tabLabels(form.visibleTabs)}
              </summary>
              <div className="admin-multiselect-panel">
                {NAV_TABS.map((tab) => (
                  <label key={tab.key} className="admin-multiselect-option">
                    <input
                      type="checkbox"
                      checked={form.visibleTabs.includes(tab.key)}
                      onChange={() => toggleTab(tab.key)}
                    />
                    {tab.label}
                  </label>
                ))}
              </div>
            </details>
          </div>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.allDepartments}
              onChange={(e) => setForm((prev) => ({ ...prev, allDepartments: e.target.checked }))}
            />
            Все подразделения
          </label>
          <p className="settings-description">
            Пользователи этой роли видят на закладке «Касса» кассы всех подразделений и цехов, а колокольчик
            контроля заявок в планировщике считает просроченные заявки всех цехов. Без галки пользователь
            видит только свой цех (выбранный в его карточке).
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.cashCorrection}
              onChange={(e) => setForm((prev) => ({ ...prev, cashCorrection: e.target.checked }))}
            />
            Корректировка кассы
          </label>
          <p className="settings-description">
            Только пользователи этой роли могут вносить и менять записи кассы за любой день. Без галки — только
            за сегодняшний.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.requestDisqualifyUnchecked}
              onChange={(e) => setForm((prev) => ({ ...prev, requestDisqualifyUnchecked: e.target.checked }))}
            />
            Дисквалификация заявок без попыток
          </label>
          <p className="settings-description">
            Пользователи этой роли могут дисквалифицировать заявку на ремонт, по которой ещё нет двух попыток
            связаться с клиентом. Без галки заявку можно дисквалифицировать только после двух попыток. У роли
            «Админ» это право есть всегда.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.manualPayments}
              onChange={(e) => setForm((prev) => ({ ...prev, manualPayments: e.target.checked }))}
            />
            Ручная оплата ЗН
          </label>
          <p className="settings-description">
            Пользователи этой роли видят на закладке «История оплат» заказ-наряда кнопку «Внести оплату» и могут
            менять и удалять внесённые вручную оплаты. Каждое действие пишется в журнал.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.taskBoardEmployeeFilter}
              onChange={(e) => setForm((prev) => ({ ...prev, taskBoardEmployeeFilter: e.target.checked }))}
            />
            Выбор сотрудника на доске задач
          </label>
          <p className="settings-description">
            Пользователи этой роли могут выбирать сотрудника в фильтре доски задач CRM. Без галки в фильтре
            всегда «Все», менять его нельзя.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.videoJobsManage}
              onChange={(e) => setForm((prev) => ({ ...prev, videoJobsManage: e.target.checked }))}
            />
            Записи видеоконтроля
          </label>
          <p className="settings-description">
            Пользователи этой роли могут удалять записи планировщика, созданные видеоконтролем, и менять в них
            пост, дату и время. Без галки такие записи можно только редактировать (клиент, ЗН, работы, статус и
            т. п.), но не удалять и не переносить.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.cashView}
              onChange={(e) => setForm((prev) => ({ ...prev, cashView: e.target.checked }))}
            />
            Видеть кассу
          </label>
          <p className="settings-description">
            Без галки пользователи этой роли работают с кассой как обычно, но видят в ней только записи, которые
            сделали сами (в списке, суммах колонок, поиске и Excel). Остатки на начало и на конец у всех
            одинаковые, по всей кассе. С галкой видна вся касса.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.plannerAnyStatusOrders}
              onChange={(e) => setForm((prev) => ({ ...prev, plannerAnyStatusOrders: e.target.checked }))}
            />
            ЗН в любом статусе (планировщик)
          </label>
          <p className="settings-description">
            При выборе заказ-наряда в записи планировщика пользователи этой роли видят в поиске и закрытые, и
            выполненные заказ-наряды, даже если в настройках включено «не показывать закрытые».
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.bonusCalc}
              onChange={(e) => setForm((prev) => ({ ...prev, bonusCalc: e.target.checked }))}
            />
            Расчет бонусов (Финансы)
          </label>
          <div className="settings-subchecks">
            {(
              [
                ["bonusCalcManager", "Управляющий"],
                ["bonusCalcInsurance", "Страховщик"],
                ["bonusCalcReceptionist", "Мастер приемщик"],
              ] as const
            ).map(([key, label]) => (
              <label key={key} className="settings-checkbox settings-checkbox--sub">
                <input
                  type="checkbox"
                  disabled={!form.bonusCalc}
                  checked={form.bonusCalc && form[key]}
                  onChange={(e) => setForm((prev) => ({ ...prev, [key]: e.target.checked }))}
                />
                {label}
              </label>
            ))}
          </div>
          <p className="settings-description">
            Отметьте закладки, которые увидит роль на листе «Финансы» → «Расчет бонусов». Если лист «Финансы»
            закрыт в закладках роли, он откроется только ради закладки «Расчет бонусов»: останутся лишь
            отмеченные плашки, а Прибыль, Бонусный фонд, Страховые, Расходы и Дебиторка скрыты. Если лист
            «Финансы» открыт, видны все его закладки, а в «Расчете бонусов» только отмеченные плашки.
          </p>

          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={form.videoArchive}
              onChange={(e) => setForm((prev) => ({ ...prev, videoArchive: e.target.checked }))}
            />
            Видеоархив (бокс → Архив)
          </label>
          <p className="settings-description">
            Пользователи этой роли смотрят запись камер за последние дни и сохраняют клипы. Включено у
            Админа и Директора.
          </p>
        </div>

        {error && <p className="admin-form-error">{error}</p>}
        <div className="admin-form-actions">
          <span className="admin-form-actions-spacer" />
          <button type="button" className="admin-btn" onClick={close}>
            Отмена
          </button>
          <button type="button" className="admin-btn admin-btn-primary" onClick={save}>
            Сохранить
          </button>
        </div>
      </AdminModal>

      <AdminModal open={pendingDelete !== null} title="Удалить правило доступа?" onClose={() => setPendingDelete(null)}>
        <p>
          Точно хотите удалить правило для роли «{pendingDelete?.role}»? Роль вернётся к видимости по умолчанию
          (все закладки).
        </p>
        {deleteError && <p className="admin-form-error">{deleteError}</p>}
        <div className="admin-form-actions">
          <span className="admin-form-actions-spacer" />
          <button type="button" className="admin-btn" onClick={() => setPendingDelete(null)}>
            Отмена
          </button>
          <button type="button" className="admin-btn admin-btn-danger" onClick={confirmDelete}>
            Удалить
          </button>
        </div>
      </AdminModal>
    </div>
  );
}
