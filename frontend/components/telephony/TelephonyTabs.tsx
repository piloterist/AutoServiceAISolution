"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { TaskBoard } from "@/components/crm/TaskBoard";
import {
  ControlTasksProvider,
  EmployeesProvider,
  WorkshopsProvider,
  phoneKey,
} from "@/components/crm/WorkshopsContext";
import { LeadsView } from "@/components/leads/LeadsView";
import { WorkOrdersTable } from "@/components/WorkOrdersTable";
import { CallEditProvider } from "@/components/telephony/CallEditCells";
import { ConversionView } from "@/components/telephony/ConversionView";
import { TelephonyStatsView } from "@/components/telephony/TelephonyStatsView";
import type { CrmTask, CrmTaskListResponse, Employee, SlesarkaStatus, SourceSummaryResponse, WebsiteLead, Workshop } from "@/lib/backend-api";

type TabKey = "board" | "calls" | "conversion" | "leads" | "requests";

const TABS: { key: TabKey; label: string }[] = [
  { key: "board", label: "Доска задач" },
  { key: "calls", label: "Звонки" },
  { key: "conversion", label: "Конверсия звонков" },
  { key: "leads", label: "Заявки с сайта" },
  { key: "requests", label: "Заявки на ремонт" },
];

/** "CRM" page tabs: Доска задач / Звонки / Конверсия звонков / Заявки с сайта / Заявки на ремонт.
 * The views stay mounted once opened (the inactive one is just hidden) so switching
 * back doesn't throw away a loaded period, an expanded source or a phone-number
 * search. */
export function TelephonyTabs({
  initialSummary,
  workshops,
  boardWorkshopId,
  employees,
  currentEmployeeId,
  boardEmployeeId,
  canPickBoardEmployee = true,
  slesarkaStatuses,
  fivesystemsApiEnabled,
  boardRefreshSec = 120,
  initialTab = "board",
  conversionFrom,
  conversionTo,
  conversionCohort,
  conversionDepartments,
  conversionIncludeRequests,
  initialLeads,
  initialLeadId,
  initialTaskId,
  backHref,
  historyPhones,
  historySince,
}: {
  initialSummary: SourceSummaryResponse;
  /** The board's цех filter options. */
  workshops: Workshop[];
  /** The цех the board opens on - the user's own or the planner badge's; "Все" if none. */
  boardWorkshopId?: string | null;
  /** The directory's employees: the board's "Сотрудник" filter and the dialog's list. */
  employees: Employee[];
  /** The employee the logged-in user is linked to (preselected in the "На контроль" dialog). */
  currentEmployeeId: string | null;
  /** The board opens on this employee - the user's own, but "Все" (null) for Админ / Управляющий. */
  boardEmployeeId?: string | null;
  /** Право «Выбор сотрудника на доске задач»: без него фильтр «Сотрудник» закреплён на «Все». */
  canPickBoardEmployee?: boolean;
  /** The planner record form opened from the board (drag to «Записан на осмотр»). */
  slesarkaStatuses: SlesarkaStatus[];
  fivesystemsApiEnabled: boolean;
  /** Автообновление доски задач, секунд (0 - выключено): Настройки → «Автообновление доски». */
  boardRefreshSec?: number;
  initialTab?: TabKey;
  // Deep link from the Аналитика donuts (see ConversionView's props).
  conversionFrom?: string;
  conversionTo?: string;
  conversionCohort?: string;
  conversionDepartments?: string;
  conversionIncludeRequests?: boolean;
  // null = the leads could not be loaded (the tab says so).
  initialLeads: WebsiteLead[] | null;
  // /telephony?tab=leads&id=... (the planner's envelope icon) opens this lead.
  initialLeadId?: string;
  // /telephony?tab=board&task=... (кнопка «Перейти к задаче» в записи планировщика): открывает эту карточку.
  initialTaskId?: string;
  backHref?: string;
  // /telephony?phone=...&since=... (repair request's "Все звонки"): opens the phone-number history.
  historyPhones?: string;
  historySince?: string;
}) {
  const [tab, setTab] = useState<TabKey>(initialTab);
  // "Конверсия" loads its (heavier) data only once it's first opened.
  const [conversionOpened, setConversionOpened] = useState(initialTab === "conversion");
  const [leadsOpened, setLeadsOpened] = useState(initialTab === "leads");
  // The requests table fetches the work orders list (heavy) - only once its tab is first opened.
  const [requestsOpened, setRequestsOpened] = useState(initialTab === "requests");

  // Cards in work by phone: the "На контроль" button of a call shows the card's column instead.
  // Reloaded on every tab change (the board moves cards around).
  const [controlTasks, setControlTasks] = useState<Record<string, CrmTask>>({});
  useEffect(() => {
    let cancelled = false;
    fetch("/api/crm-tasks", { cache: "no-store" })
      .then((res) => (res.ok ? (res.json() as Promise<CrmTaskListResponse>) : null))
      .then((data) => {
        if (cancelled || !data) return;
        const next: Record<string, CrmTask> = {};
        for (const task of data.items) {
          if (task.status === "control" || task.status === "inspection" || task.status === "thinking") {
            next[phoneKey(task.phone)] = task;
          }
        }
        setControlTasks(next);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [tab]);
  const registerTask = useCallback((task: CrmTask) => {
    setControlTasks((prev) => ({ ...prev, [phoneKey(task.phone)]: task }));
  }, []);
  // The card the calls' status button pointed at: the board shows it, the rest dimmed.
  const [highlightId, setHighlightId] = useState<string | null>(null);
  const showTask = useCallback((task: CrmTask) => {
    setHighlightId(task.id);
    setTab("board");
  }, []);
  const controlValue = useMemo(
    () => ({ byPhone: controlTasks, register: registerTask, show: showTask }),
    [controlTasks, registerTask, showTask],
  );

  const selectTab = (key: TabKey) => {
    setTab(key);
    if (key === "conversion") setConversionOpened(true);
    if (key === "leads") setLeadsOpened(true);
    if (key === "requests") setRequestsOpened(true);
  };

  return (
    <WorkshopsProvider value={workshops}>
      <EmployeesProvider value={{ employees, currentEmployeeId }}>
      <ControlTasksProvider value={controlValue}>
      <CallEditProvider>
      <div className="admin-tabs">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            className={t.key === tab ? "admin-tab admin-tab--on" : "admin-tab"}
            onClick={() => selectTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div hidden={tab !== "board"}>
        <TaskBoard
          workshops={workshops}
          initialWorkshopId={boardWorkshopId}
          employees={employees}
          initialEmployeeId={boardEmployeeId}
          employeeFilterLocked={!canPickBoardEmployee}
          slesarkaStatuses={slesarkaStatuses}
          fivesystemsApiEnabled={fivesystemsApiEnabled}
          refreshSec={boardRefreshSec}
          active={tab === "board"}
          highlightId={highlightId}
          openTaskId={initialTaskId}
          backHref={backHref}
          onClearHighlight={() => setHighlightId(null)}
        />
      </div>
      <div hidden={tab !== "calls"}>
        <TelephonyStatsView initialSummary={initialSummary} historyPhones={historyPhones} historySince={historySince} />
      </div>
      {conversionOpened && (
        <div hidden={tab !== "conversion"}>
          <ConversionView
            initialStart={conversionFrom}
            initialEnd={conversionTo}
            initialCohort={conversionCohort}
            initialDepartments={conversionDepartments}
            includeRequests={conversionIncludeRequests}
          />
        </div>
      )}
      {leadsOpened && (
        <div hidden={tab !== "leads"}>
          {initialLeads ? (
            <LeadsView initialLeads={initialLeads} initialOpenId={initialLeadId} />
          ) : (
            <div className="card" style={{ borderColor: "var(--down)" }}>
              <p>Не удалось загрузить заявки с сайта</p>
            </div>
          )}
        </div>
      )}
      {requestsOpened && (
        <div hidden={tab !== "requests"}>
          <WorkOrdersTable requestsMode />
        </div>
      )}
      </CallEditProvider>
      </ControlTasksProvider>
      </EmployeesProvider>
    </WorkshopsProvider>
  );
}
