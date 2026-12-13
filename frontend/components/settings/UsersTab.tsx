"use client";

import { useMemo, useState } from "react";

import { usersApi } from "@/lib/admin-client";
import { USER_ROLES, USER_THEMES } from "@/lib/admin-constants";
import type { Employee, KpiReport, OrgDepartment, OrgUser, Workshop } from "@/lib/backend-api";
import { REPAIR_TYPE_FILTERS } from "@/lib/planner-constants";

import { AdminModal } from "./AdminModal";
import { DEFAULT_CALLBACK_MINUTES, KpiFields, KpiPeriodDialog, KpiReportDialog } from "./UserKpi";

type FormState = {
  full_name: string;
  login: string;
  password: string;
  role: string;
  theme: string;
  department_id: string; // "" = не выбрано
  workshop_id: string;
  default_repair_type: string; // "" = не задано
  employee_id: string; // "" = не привязан
  kpi_source_lines: string[];
  kpi_callback_minutes: string;
  kpi_control_calls: boolean;
};

function emptyForm(): FormState {
  return {
    full_name: "",
    login: "",
    password: "",
    role: USER_ROLES[USER_ROLES.length - 1],
    theme: USER_THEMES[0].value,
    department_id: "",
    workshop_id: "",
    default_repair_type: "",
    employee_id: "",
    kpi_source_lines: [],
    kpi_callback_minutes: DEFAULT_CALLBACK_MINUTES,
    kpi_control_calls: false,
  };
}

function toForm(user: OrgUser): FormState {
  return {
    full_name: user.full_name,
    login: user.login,
    password: "",
    role: user.role,
    theme: user.theme,
    department_id: user.department_id ?? "",
    workshop_id: user.workshop_id ?? "",
    default_repair_type: user.default_repair_type ?? "",
    employee_id: user.employee_id ?? "",
    kpi_source_lines: user.kpi_source_lines ?? [],
    kpi_callback_minutes: String(user.kpi_callback_minutes ?? 120),
    kpi_control_calls: user.kpi_control_calls ?? false,
  };
}

export function UsersTab({
  initialUsers,
  departments,
  workshops,
  employees,
}: {
  initialUsers: OrgUser[];
  departments: OrgDepartment[];
  workshops: Workshop[];
  employees: Employee[];
}) {
  const [users, setUsers] = useState(initialUsers);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [editing, setEditing] = useState<OrgUser | "new" | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm());
  const [error, setError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<OrgUser | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  // «Отчет по KPI»: окно выбора периода, затем сам отчёт.
  const [kpiPeriodOpen, setKpiPeriodOpen] = useState(false);
  const [kpiReport, setKpiReport] = useState<KpiReport | null>(null);

  const selected = users.find((u) => u.id === selectedId) ?? null;
  const toggleSelect = (user: OrgUser) => {
    setSelectedId((prev) => (prev === user.id ? null : user.id));
  };

  const employeeNames = useMemo(() => new Map(employees.map((e) => [e.id, e.full_name])), [employees]);

  const availableWorkshops = useMemo(
    () => (form.department_id ? workshops.filter((w) => w.department_id === form.department_id) : workshops),
    [workshops, form.department_id],
  );

  // An employee can belong to one user only: those already linked to ANOTHER user
  // are not offered (the server refuses them too).
  const availableEmployees = useMemo(() => {
    const editingId = editing && editing !== "new" ? editing.id : null;
    const taken = new Set(
      users.filter((u) => u.employee_id && u.id !== editingId).map((u) => u.employee_id as string),
    );
    return employees
      .filter((e) => !taken.has(e.id))
      .sort((a, b) => a.full_name.localeCompare(b.full_name));
  }, [employees, users, editing]);

  const openNew = () => {
    setForm(emptyForm());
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

  const openKpiReport = () => {
    const minutes = Number(form.kpi_callback_minutes);
    if (form.kpi_source_lines.length === 0) return setError("Для отчёта выберите источники звонков");
    if (!Number.isInteger(minutes) || minutes < 1) return setError("Время на перезвон: целое число минут от 1");
    setError(null);
    setKpiPeriodOpen(true);
  };

  const save = async () => {
    if (!form.full_name.trim()) return setError("Укажите ФИО");
    if (!form.login.trim()) return setError("Укажите логин");
    if (editing === "new" && form.password.length < 4) return setError("Пароль минимум 4 символа");
    if (form.password && form.password.length < 4) return setError("Пароль минимум 4 символа");
    const kpiMinutes = Number(form.kpi_callback_minutes);
    if (!Number.isInteger(kpiMinutes) || kpiMinutes < 1 || kpiMinutes > 10080) {
      return setError("Время на перезвон: целое число минут от 1");
    }

    try {
      if (editing === "new") {
        const created = await usersApi.create({
          full_name: form.full_name.trim(),
          login: form.login.trim(),
          password: form.password,
          role: form.role,
          theme: form.theme,
          department_id: form.department_id || null,
          workshop_id: form.workshop_id || null,
          default_repair_type: form.default_repair_type || null,
          employee_id: form.employee_id || null,
          kpi_source_lines: form.kpi_source_lines,
          kpi_callback_minutes: kpiMinutes,
          kpi_control_calls: form.kpi_control_calls,
        });
        setUsers((prev) => [...prev, created].sort((a, b) => a.full_name.localeCompare(b.full_name)));
      } else if (editing) {
        const updated = await usersApi.update(editing.id, {
          full_name: form.full_name.trim(),
          login: form.login.trim(),
          password: form.password || null,
          role: form.role,
          theme: form.theme,
          department_id: form.department_id || null,
          workshop_id: form.workshop_id || null,
          default_repair_type: form.default_repair_type || null,
          employee_id: form.employee_id || null,
          kpi_source_lines: form.kpi_source_lines,
          kpi_callback_minutes: kpiMinutes,
          kpi_control_calls: form.kpi_control_calls,
        });
        setUsers((prev) =>
          prev.map((u) => (u.id === updated.id ? updated : u)).sort((a, b) => a.full_name.localeCompare(b.full_name)),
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
      await usersApi.remove(pendingDelete.id);
      setUsers((prev) => prev.filter((u) => u.id !== pendingDelete.id));
      setSelectedId(null);
      setPendingDelete(null);
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Не удалось удалить");
    }
  };

  return (
    <div className="card">
      <div className="admin-toolbar">
        <h2 className="chart-title">Пользователи</h2>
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
            <th>ФИО</th>
            <th>Логин</th>
            <th>Роль</th>
            <th>Тема</th>
            <th>Подразделение</th>
            <th>Сотрудник</th>
          </tr>
        </thead>
        <tbody>
          {users.map((user) => (
            <tr
              key={user.id}
              className={user.id === selectedId ? "admin-row admin-row--selected" : "admin-row"}
              onClick={() => toggleSelect(user)}
            >
              <td>{user.full_name}</td>
              <td>{user.login}</td>
              <td>{user.role}</td>
              <td>{USER_THEMES.find((t) => t.value === user.theme)?.label ?? user.theme}</td>
              <td>{user.department_name ?? "—"}</td>
              <td>
                {user.employee_id ? (
                  (employeeNames.get(user.employee_id) ?? "—")
                ) : (
                  <span className="admin-hint">не привязан</span>
                )}
              </td>
            </tr>
          ))}
          {users.length === 0 && (
            <tr>
              <td colSpan={6} className="admin-empty-row">
                Пользователей пока нет
              </td>
            </tr>
          )}
        </tbody>
      </table>

      <AdminModal
        open={editing !== null}
        title={editing === "new" ? "Новый пользователь" : "Изменить пользователя"}
        onClose={close}
        wide
      >
        <div className="admin-form-grid admin-form-grid--3">
          <div className="admin-form-field">
            <label htmlFor="user-full-name">ФИО</label>
            <input
              id="user-full-name"
              value={form.full_name}
              onChange={(e) => setForm((prev) => ({ ...prev, full_name: e.target.value }))}
              autoFocus
            />
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-login">Логин</label>
            <input
              id="user-login"
              value={form.login}
              onChange={(e) => setForm((prev) => ({ ...prev, login: e.target.value }))}
            />
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-password">
              Пароль {editing !== "new" && <span className="admin-hint">(оставьте пустым, чтобы не менять)</span>}
            </label>
            <input
              id="user-password"
              type="password"
              value={form.password}
              onChange={(e) => setForm((prev) => ({ ...prev, password: e.target.value }))}
              autoComplete="new-password"
            />
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-role">Роль</label>
            <select
              id="user-role"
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
            <label htmlFor="user-theme">Тема</label>
            <select
              id="user-theme"
              value={form.theme}
              onChange={(e) => setForm((prev) => ({ ...prev, theme: e.target.value }))}
            >
              {USER_THEMES.map((theme) => (
                <option key={theme.value} value={theme.value}>
                  {theme.label}
                </option>
              ))}
            </select>
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-department">Подразделение</label>
            <select
              id="user-department"
              value={form.department_id}
              onChange={(e) => setForm((prev) => ({ ...prev, department_id: e.target.value, workshop_id: "" }))}
            >
              <option value="">—</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-workshop">Цех</label>
            <select
              id="user-workshop"
              value={form.workshop_id}
              onChange={(e) => setForm((prev) => ({ ...prev, workshop_id: e.target.value }))}
            >
              <option value="">—</option>
              {availableWorkshops.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.department_name} / {w.workshop_type}
                </option>
              ))}
            </select>
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-default-repair-type">
              Вид ремонта по умолчанию <span className="admin-hint">(для кузовного планировщика)</span>
            </label>
            <select
              id="user-default-repair-type"
              value={form.default_repair_type}
              onChange={(e) => setForm((prev) => ({ ...prev, default_repair_type: e.target.value }))}
            >
              <option value="">— не задано —</option>
              {REPAIR_TYPE_FILTERS.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </div>

          <div className="admin-form-field">
            <label htmlFor="user-employee">
              Сотрудник <span className="admin-hint">(из справочника «Сотрудники», один сотрудник — один пользователь)</span>
            </label>
            <select
              id="user-employee"
              value={form.employee_id}
              onChange={(e) => setForm((prev) => ({ ...prev, employee_id: e.target.value }))}
            >
              <option value="">— не привязан —</option>
              {availableEmployees.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.full_name} — {e.specialty}
                </option>
              ))}
            </select>
          </div>
        </div>

        <KpiFields
          value={{
            lines: form.kpi_source_lines,
            minutes: form.kpi_callback_minutes,
            control: form.kpi_control_calls,
          }}
          onChange={(next) =>
            setForm((prev) => ({
              ...prev,
              kpi_source_lines: next.lines,
              kpi_callback_minutes: next.minutes,
              kpi_control_calls: next.control,
            }))
          }
          onOpenReport={openKpiReport}
        />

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

      {kpiPeriodOpen && (
        <KpiPeriodDialog
          lines={form.kpi_source_lines}
          minutes={Number(form.kpi_callback_minutes)}
          onClose={() => setKpiPeriodOpen(false)}
          onReport={(report) => {
            setKpiPeriodOpen(false);
            setKpiReport(report);
          }}
        />
      )}
      {kpiReport && <KpiReportDialog report={kpiReport} onClose={() => setKpiReport(null)} />}

      <AdminModal open={pendingDelete !== null} title="Удалить пользователя?" onClose={() => setPendingDelete(null)}>
        <p>
          Точно хотите удалить «{pendingDelete?.full_name}»? Данные восстановить будет невозможно.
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
