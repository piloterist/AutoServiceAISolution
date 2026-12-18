"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import Link from "next/link";

import type { BayIssue, OverdueRequest, OverdueRequestsResponse, PlannerWorkOrder } from "@/lib/backend-api";
import { eventSnapshotUrl } from "@/lib/bays-client";
import { AdminModal } from "@/components/settings/AdminModal";
import { ERRORS_CHANGED_EVENT } from "@/lib/errors-badge";

const SHOP_TZ = "Europe/Moscow";
const REFRESH_MS = 30_000;

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", {
    timeZone: SHOP_TZ,
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDay(iso: string): string {
  return new Date(iso).toLocaleDateString("ru-RU", { timeZone: SHOP_TZ, day: "2-digit", month: "2-digit" });
}

// "9991234567" -> "+7 999 123-45-67" (как в планировщике).
function formatPhone(phone: string | null): string {
  const digits = (phone ?? "").replace(/\D/g, "").slice(-10);
  if (digits.length !== 10) return phone ?? "";
  return `+7 ${digits.slice(0, 3)} ${digits.slice(3, 6)}-${digits.slice(6, 8)}-${digits.slice(8, 10)}`;
}

// Подписи видов ошибок видеоконтроля. Текст самой ошибки (message) приходит с бэкенда готовым;
// новый вид без подписи здесь показывается без ярлыка, а не ломает лист.
const ISSUE_KIND_LABEL: Record<string, string> = {
  no_work_order: "Нет заказ-наряда",
  no_body_plan: "Нет в плане кузовного",
  exit_without_entry: "Выезд без въезда",
  import_stale: "Нет данных из 1С",
};

// День ошибки по Москве (YYYY-MM-DD) для открытия истории бокса именно в этот день.
function shopDay(iso: string): string {
  return new Date(iso).toLocaleDateString("sv-SE", { timeZone: SHOP_TZ });
}

/** «Перейти к истории»: история бокса за день ошибки, заезд ошибки подсвечен; «назад» ведёт в лист ошибок. */
function HistoryLink({ issue }: { issue: BayIssue }) {
  if (!issue.bay_id || issue.kind === "import_stale") return null;
  const params = new URLSearchParams({
    bay: issue.bay_id,
    name: issue.bay_name,
    date: shopDay(issue.occurred_at),
    from: "errors",
  });
  if (issue.entry_event_id) params.set("event", issue.entry_event_id);
  return (
    <Link href={`/bays/history?${params.toString()}`} className="admin-btn">
      Перейти к истории
    </Link>
  );
}

function IssueHead({ issue }: { issue: BayIssue }) {
  const kindLabel = ISSUE_KIND_LABEL[issue.kind];
  if (issue.kind === "import_stale") {
    // Не про машину и бокс: ошибка выгрузки из 1С.
    return (
      <>
        <div className="errors-title">
          Импорт из 1С<span className="gate-flag gate-flag--down"> {kindLabel}</span>
        </div>
        <div className="errors-sub">обнаружено {formatDateTime(issue.occurred_at)}</div>
      </>
    );
  }
  return (
    <>
      <div className="errors-title">
        {issue.plate ?? "Номер не распознан"} · {issue.bay_name}
        {kindLabel ? <span className="gate-flag gate-flag--down"> {kindLabel}</span> : null}
      </div>
      <div className="errors-sub">
        {issue.workshop_label} · {issue.kind === "exit_without_entry" ? "выехала" : "заехала"}{" "}
        {formatDateTime(issue.occurred_at)}
      </div>
    </>
  );
}

/** «Исправить»: диалог закрытия ошибки. Можно выбрать заказ-наряд (машину без номера или
 * иностранную по номеру не найти) из списка цеха, где возникла ошибка (подразделения цеха из
 * Настроек), и/или написать комментарий - что-то одно обязательно. */
function chosenText(wo: PlannerWorkOrder): string {
  return `${wo.external_number} · ${wo.vehicle_description ?? "—"} · ${wo.customer_name ?? "—"}`;
}

function FixDialog({
  issue,
  onClose,
  onSaved,
}: {
  issue: BayIssue;
  onClose: () => void;
  onSaved: (issues: BayIssue[]) => void;
}) {
  const withOrders = issue.kind === "no_work_order";
  const [query, setQuery] = useState("");
  const [options, setOptions] = useState<PlannerWorkOrder[]>([]);
  const [chosen, setChosen] = useState<PlannerWorkOrder | null>(null);
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pickerRef = useRef<HTMLDivElement>(null);

  // Список закрывается кликом вне поля.
  useEffect(() => {
    if (!listOpen) return;
    const onOutside = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) setListOpen(false);
    };
    document.addEventListener("mousedown", onOutside);
    return () => document.removeEventListener("mousedown", onOutside);
  }, [listOpen]);

  useEffect(() => {
    if (!withOrders || !listOpen) return;
    let cancelled = false;
    setLoading(true);
    const timer = setTimeout(() => {
      fetch(`/api/errors/${issue.id}/work-orders?q=${encodeURIComponent(query.trim())}`, { cache: "no-store" })
        .then((res) => (res.ok ? (res.json() as Promise<PlannerWorkOrder[]>) : Promise.reject(new Error(`${res.status}`))))
        .then((found) => {
          if (!cancelled) {
            setOptions(found);
            setError(null);
          }
        })
        .catch(() => {
          if (!cancelled) setError("Не удалось загрузить заказ-наряды");
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 200);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [withOrders, listOpen, query, issue.id]);

  const save = async () => {
    if (!chosen && !note.trim()) {
      setError("Выберите заказ-наряд или напишите комментарий");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = chosen
        ? await fetch(`/api/errors/${issue.id}/work-order`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ work_order_id: chosen.id, note: note.trim() || null }),
          })
        : await fetch(`/api/errors/${issue.id}/resolve`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ note: note.trim() }),
          });
      if (!res.ok) throw new Error(`${res.status}`);
      onSaved(((await res.json()) as { issues: BayIssue[] }).issues);
      window.dispatchEvent(new Event(ERRORS_CHANGED_EVENT)); // вкладка «Ошибки» перекрасится сразу
      onClose();
    } catch {
      setError("Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AdminModal open title={`Исправить: ${issue.plate ?? "номер не распознан"} · ${issue.bay_name}`} onClose={onClose}>
      <div className="errors-fix">
        <p className="errors-fix-message">{issue.message}</p>
        {withOrders && (
          <div className="admin-form-field planner-autocomplete" ref={pickerRef}>
            <label htmlFor="errors-fix-wo">Заказ-наряд</label>
            <input
              id="errors-fix-wo"
              value={chosen ? chosenText(chosen) : query}
              onChange={(e) => {
                setChosen(null);
                setQuery(e.target.value);
                setListOpen(true);
              }}
              onFocus={() => setListOpen(true)}
              placeholder="Начните вводить номер, автомобиль, VIN или клиента…"
              autoComplete="off"
              disabled={busy}
            />
            <span className="errors-fix-hint">Показаны заказ-наряды цеха «{issue.workshop_label}» за последние 100 дней</span>
            {listOpen && (
              <ul className="planner-autocomplete-list errors-fix-list">
                {options.map((wo) => (
                  <li key={wo.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setChosen(wo);
                        setListOpen(false);
                        setError(null);
                      }}
                    >
                      <span className="planner-autocomplete-number">{wo.external_number}</span>
                      <span className="planner-autocomplete-detail">
                        {wo.vehicle_description ?? "—"} · {wo.customer_name ?? "—"}
                      </span>
                    </button>
                  </li>
                ))}
                {!loading && options.length === 0 && (
                  <li className="errors-fix-empty">Заказ-нарядов не найдено (подразделения цеха задаются в Настройках)</li>
                )}
              </ul>
            )}
          </div>
        )}
        <div className="admin-form-field">
          <label htmlFor="errors-fix-note">Комментарий</label>
          <textarea
            id="errors-fix-note"
            className="errors-fix-note"
            rows={3}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder={withOrders ? "Необязательно, если выбран заказ-наряд" : "Что сделано"}
            maxLength={500}
            disabled={busy}
          />
        </div>
        {error && <p className="errors-fail">{error}</p>}
        <div className="admin-form-actions">
          <button type="button" className="admin-btn admin-btn-primary" disabled={busy} onClick={() => void save()}>
            Сохранить
          </button>
          <button type="button" className="admin-btn" disabled={busy} onClick={onClose}>
            Отмена
          </button>
        </div>
      </div>
    </AdminModal>
  );
}

/** Лист «Ошибки» (product ask, 2026-11-05): каждая машина в боксе должна быть с заказ-нарядом;
 * у ворот кузовного - с записью в плане (2026-11-19: «нет в плане», «выезд без въезда»).
 * Нет заказ-наряда - здесь появляется ошибка; управляющий оформляет заказ-наряд (ошибка
 * закроется сама) или нажимает «Исправить»: выбирает заказ-наряд цеха и/или пишет комментарий. Исправленные уходят вниз серыми. */
export function ErrorsView({
  initialIssues,
  focusIssueId = null,
}: {
  initialIssues: BayIssue[];
  /** Строка, на которую перешли из записи планировщика: прокрутка и рамка. */
  focusIssueId?: string | null;
}) {
  const [issues, setIssues] = useState(initialIssues);
  const [error, setError] = useState<string | null>(null);
  // Просроченные звонки по заявкам на ремонт (все цеха): не хранятся, а вычисляются, поэтому
  // сами исчезают из списка, как только дозвонились, создан заказ-наряд или заявку дисквалифицировали.
  const [requests, setRequests] = useState<OverdueRequest[]>([]);
  const [requestsError, setRequestsError] = useState<string | null>(null);
  // Контроль заявок выключен в настройках - раздела про просроченные заявки нет совсем.
  // Пока ответа нет, раздел скрыт (чтобы не мигал у тех, у кого контроль выключен).
  const [requestControlEnabled, setRequestControlEnabled] = useState(false);

  const reloadRequests = useCallback(async () => {
    try {
      const res = await fetch("/api/repair-requests/overdue?scope=all", { cache: "no-store" });
      if (!res.ok) throw new Error(`${res.status}`);
      const data = (await res.json()) as OverdueRequestsResponse;
      setRequestControlEnabled(data.enabled);
      setRequests(data.items);
      setRequestsError(null);
    } catch {
      setRequestsError("Не удалось обновить просроченные заявки");
    }
  }, []);

  useEffect(() => {
    void reloadRequests();
    const timer = setInterval(reloadRequests, REFRESH_MS);
    return () => clearInterval(timer);
  }, [reloadRequests]);

  const reload = useCallback(async () => {
    try {
      const res = await fetch("/api/errors", { cache: "no-store" });
      if (!res.ok) throw new Error(`${res.status}`);
      setIssues(((await res.json()) as { issues: BayIssue[] }).issues);
      setError(null);
    } catch {
      setError("Не удалось обновить список");
    }
  }, []);

  useEffect(() => {
    const timer = setInterval(reload, REFRESH_MS);
    return () => clearInterval(timer);
  }, [reload]);

  const [fixing, setFixing] = useState<BayIssue | null>(null);

  // Переход «К ошибке» из записи планировщика: строка находится на листе, прокручивается в центр.
  useEffect(() => {
    if (!focusIssueId) return;
    document.getElementById(`issue-${focusIssueId}`)?.scrollIntoView({ block: "center" });
  }, [focusIssueId]);
  const itemClass = (base: string, issue: BayIssue) =>
    issue.id === focusIssueId ? `${base} errors-item--target` : base;

  const open = issues.filter((i) => !i.resolved_at && i.kind !== "import_stale");
  // Ошибка выгрузки из 1С - не про видеоконтроль: свой раздел, виден только пока ошибка открыта.
  const importOpen = issues.filter((i) => !i.resolved_at && i.kind === "import_stale");
  const resolved = issues.filter((i) => i.resolved_at);

  return (
    <div className="card errors-page">
      <h1 className="planner-title">Ошибки</h1>
      <p className="errors-hint">
        Машина стоит в боксе, а заказ-наряда по её номеру нет. Оформите заказ-наряд в 1С (ошибка закроется сама) или
        нажмите «Исправить»: выберите заказ-наряд вручную либо напишите комментарий.
      </p>
      {error && <p className="errors-fail">{error}</p>}

      {requestControlEnabled && (
        <>
          <h2 className="errors-subtitle">Заявки без звонка клиенту</h2>
          <p className="errors-hint">
            Первый или второй звонок по заявке на ремонт просрочен (сроки и правила - в Настройках, «Контроль заявок»).
            Ошибка закроется сама, когда дозвонились, создан заказ-наряд или заявку дисквалифицировали.
          </p>
          {requestsError && <p className="errors-fail">{requestsError}</p>}
          {requests.length === 0 ? (
            <p className="errors-empty">Просроченных заявок нет.</p>
          ) : (
            <ul className="errors-list">
              {requests.map((request) => (
                <li key={request.id} className="errors-item errors-item--open">
                  <div className="errors-body">
                    <div className="errors-title">
                      <Link className="errors-request-link" href={`/work-orders/${request.id}`}>
                        {request.external_number}
                      </Link>
                      {request.customer_name ? ` — ${request.customer_name}` : ""}
                    </div>
                    <div className="errors-sub">
                      {[formatPhone(request.phone), request.vehicle_description, request.department]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                    <div>
                      {request.overdue === "first" ? "Просрочен первый звонок" : "Просрочен второй звонок"}: срок был{" "}
                      {formatDay(request.deadline)}, заявка от {formatDay(request.created_at)}, попыток{" "}
                      {request.attempts_count}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      {importOpen.length > 0 && (
        <>
          <h2 className="errors-subtitle">Импорт из 1С</h2>
          <ul className="errors-list">
            {importOpen.map((issue) => (
              <li key={issue.id} id={`issue-${issue.id}`} className={itemClass("errors-item errors-item--open", issue)}>
                <div className="errors-body">
                  <IssueHead issue={issue} />
                  <div>{issue.message}</div>
                </div>
                <button type="button" className="admin-btn" onClick={() => setFixing(issue)}>
                  Исправить
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      <h2 className="errors-subtitle">Видеоконтроль: боксы и ворота</h2>
      {open.length === 0 ? (
        <p className="errors-empty">Неисправленных ошибок нет.</p>
      ) : (
        <ul className="errors-list">
          {open.map((issue) => (
            <li key={issue.id} id={`issue-${issue.id}`} className={itemClass("errors-item errors-item--open", issue)}>
              {issue.entry_event_id && (
                // eslint-disable-next-line @next/next/no-img-element
                <img className="errors-photo" src={eventSnapshotUrl(issue.entry_event_id)} alt="Кадр въезда" loading="lazy" />
              )}
              <div className="errors-body">
                <IssueHead issue={issue} />
                <div>{issue.message}</div>
              </div>
              <HistoryLink issue={issue} />
              <button type="button" className="admin-btn" onClick={() => setFixing(issue)}>
                  Исправить
                </button>
            </li>
          ))}
        </ul>
      )}

      {fixing && <FixDialog issue={fixing} onClose={() => setFixing(null)} onSaved={setIssues} />}

      {resolved.length > 0 && (
        <>
          <h2 className="errors-subtitle">Исправленные</h2>
          <ul className="errors-list">
            {resolved.map((issue) => (
              <li key={issue.id} id={`issue-${issue.id}`} className={itemClass("errors-item errors-item--resolved", issue)}>
                <div className="errors-body">
                  <IssueHead issue={issue} />
                  <div className="errors-sub">
                    Исправлена {issue.resolved_at ? formatDateTime(issue.resolved_at) : ""}
                    {issue.resolution === "auto" ? " автоматически" : issue.resolved_by ? `: ${issue.resolved_by}` : ""}
                    {issue.resolution_note ? ` — ${issue.resolution_note}` : ""}
                  </div>
                </div>
                <HistoryLink issue={issue} />
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
