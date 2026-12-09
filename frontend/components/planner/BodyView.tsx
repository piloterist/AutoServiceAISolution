"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { DateInput } from "@/components/DateInput";
import type { BodyCar, BodyCarStage, BodyCarWrite, Employee, Workshop } from "@/lib/backend-api";
import { bodyCarsApi } from "@/lib/planner-client";
import {
  CAR_STATUS_APPROVAL,
  CAR_STATUSES,
  REPAIR_TYPE_FILTERS,
  SPECIAL_CAR_STATUSES,
  type RepairTypeFilter,
} from "@/lib/planner-constants";
import { addDaysIso, addMonthsIso, diffDaysIso, formatShortDate, formatShortDay, todayIso } from "@/lib/planner-time";

import { BodyCarDialog, carToDraft, emptyCarDraft, type CarDraft } from "./BodyCarDialog";
import { RefreshBadge, useAutoRefresh } from "./useAutoRefresh";

const DAY_WIDTH = 92;
const DAYS_OPTIONS = [7, 14, 21, 28, 35] as const;
// Must match .hcar/.carc's min-width/max-width in globals.css. table.bt
// needs an exact pixel width (not the earlier width:max-content;
// min-width:100%) - with table-layout:fixed, when the table's own width
// exceeds the sum of its columns' declared widths, the browser
// distributes the extra space across ALL columns proportionally,
// including this one, so on a screen wider than the content it grew (and
// grew by a different amount depending on how many day columns there
// were) instead of staying fixed.
const CAR_COL_WIDTH = 419;

function isSpecialStatus(status: string): boolean {
  return (SPECIAL_CAR_STATUSES as readonly string[]).includes(status);
}

/** Заметно бледнее обычной палитры цветов машин (BODY_CAR_COLORS на
 * бэкенде) - product ask: "не такая яркая как остальные этапы". */
function specialStatusColor(status: string): string {
  return status === CAR_STATUS_APPROVAL ? "#e5e7eb" /* светло-серый */ : "#dcfce7" /* светло-зелёный */;
}

/** Real этапы-based span - ignores the "Согласование"/"Готова к выдаче"
 * override (see carDisplaySpan below, used everywhere else - this raw
 * version exists only for merging overlapping этапы, which are irrelevant
 * for those two statuses anyway since they never render individual этапы). */
function carSpan(car: BodyCar): { start: string; end: string } | null {
  if (car.stages.length === 0) return null;
  return {
    start: car.stages.reduce((min, s) => (s.start_date < min ? s.start_date : min), car.stages[0].start_date),
    end: car.stages.reduce((max, s) => (s.end_date > max ? s.end_date : max), car.stages[0].end_date),
  };
}

/** "Согласование"/"Готова к выдаче" - shown/filtered as a flat ±3-month
 * window from created_at regardless of их actual этапы (product ask: these
 * two statuses aren't meaningfully placed on a day-by-day timeline). Every
 * other status uses the real stage-based span. */
function carDisplaySpan(car: BodyCar): { start: string; end: string } | null {
  if (isSpecialStatus(car.status)) {
    const created = car.created_at.slice(0, 10);
    return { start: addMonthsIso(created, -3), end: addMonthsIso(created, 3) };
  }
  return carSpan(car);
}

function hasStageOn(car: BodyCar, day: string): boolean {
  return car.stages.some((s) => s.start_date <= day && s.end_date >= day);
}

/** Список машин в цеху, сверху вниз:
 *  1. "Согласование"/"Готова к выдаче" - ВСЕГДА в самом конце, независимо
 *     от этапов/дат, среди них - от самой ранней даты создания записи.
 *  2. Остальные статусы: сначала те, у кого есть этап на сегодня (среди
 *     них - от самой ранней даты создания), затем остальные (от самой
 *     поздней даты создания) - "сегодня" всегда реальное сегодня, не
 *     `currentDate`, который можно перелистнуть. */
function compareCars(a: BodyCar, b: BodyCar, today: string): number {
  const aSpecial = isSpecialStatus(a.status);
  const bSpecial = isSpecialStatus(b.status);
  if (aSpecial !== bSpecial) return aSpecial ? 1 : -1;
  if (aSpecial && bSpecial) return a.created_at.localeCompare(b.created_at);

  const aToday = hasStageOn(a, today);
  const bToday = hasStageOn(b, today);
  if (aToday !== bToday) return aToday ? -1 : 1;
  return aToday
    ? a.created_at.localeCompare(b.created_at) // раньше созданные - выше
    : b.created_at.localeCompare(a.created_at); // позже созданные - выше
}

type StageGroup = {
  stages: BodyCarStage[];
  firstIndex: number;
  lastIndex: number;
  start: string;
  end: string;
  label: string;
  employeeName: string | null;
};

/** Соседние этапы, чьи периоды совпадают или пересекаются (не просто
 * идут вплотную день-в-день - это обычный порядок по умолчанию),
 * схлопываются в одну визуальную полоску с названиями через "/" (product
 * ask). Не трогает сами данные этапов - только то, как они рисуются. */
function groupOverlappingStages(stages: BodyCarStage[]): StageGroup[] {
  const groups: StageGroup[] = [];
  stages.forEach((stage, i) => {
    const last = groups[groups.length - 1];
    if (last && stage.start_date <= last.end) {
      last.stages.push(stage);
      last.lastIndex = i;
      if (stage.end_date > last.end) last.end = stage.end_date;
      last.label = `${last.label}/${stage.stage_name}`;
      if (!last.employeeName && stage.employee_name) last.employeeName = stage.employee_name;
    } else {
      groups.push({
        stages: [stage],
        firstIndex: i,
        lastIndex: i,
        start: stage.start_date,
        end: stage.end_date,
        label: stage.stage_name,
        employeeName: stage.employee_name,
      });
    }
  });
  return groups;
}

function carMatches(car: BodyCar, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  // The record's own id: the deep link from the CRM board's card (a record without a ЗН has no other key).
  if (car.id.toLowerCase() === q) return true;
  return [car.work_order_number, car.car_description, car.vin].filter(Boolean).some((f) => f!.toLowerCase().includes(q));
}

// The linked ЗН's real ВидРемонта values, as confirmed in production data -
// "Гарантийный (бесплатный)" is deliberately folded into the same
// "Гарантийный" bucket as plain "Гарантийный", per product spec, 2026-09-30.
const WARRANTY_REPAIR_TYPES = ["Гарантийный", "Гарантийный (бесплатный)"];
const INSURANCE_REPAIR_TYPE = "Страховой";

/** Фильтр «Показ» кузовного планировщика. «Текущие» - машины, попавшие в выбранный период; «Активные» -
 * все, у кого заказ-наряд не «Закрыт» (без привязанного ЗН тоже активные); «Все» - все записи. */
type BodyScope = "current" | "active" | "all";
const BODY_SCOPES: { key: BodyScope; label: string }[] = [
  { key: "current", label: "Текущие" },
  { key: "active", label: "Активные" },
  { key: "all", label: "Все" },
];
const CLOSED_ORDER_STATUS = "Закрыт";

/** "Вид ремонта" filter (Кузовной Planner toolbar, per product spec,
 * 2026-09-30): "Текущий" is a catch-all for every ЗН that isn't
 * Гарантийный/Гарантийный (бесплатный)/Страховой - including a car with no
 * linked ЗН at all (repair_type null) - not a literal "Текущий" match. */
function carMatchesRepairTypeFilter(car: BodyCar, filter: RepairTypeFilter): boolean {
  if (filter === "Все") return true;
  if (filter === "Страховой") return car.repair_type === INSURANCE_REPAIR_TYPE;
  if (filter === "Гарантийный") return WARRANTY_REPAIR_TYPES.includes(car.repair_type ?? "");
  return car.repair_type !== INSURANCE_REPAIR_TYPE && !WARRANTY_REPAIR_TYPES.includes(car.repair_type ?? "");
}

/** Wraps BodyViewInner and forces a full remount of it (fresh state,
 * fresh useEffect, fresh fetch) after every write, by bumping `key` - see
 * the identical wrapper on MechanicalView for the full reasoning.
 *
 * `currentDate`/`daysCount` are lifted up here (not owned by BodyViewInner)
 * for exactly the same reason as MechanicalView's `currentDate`/`viewSpan`:
 * this wrapper itself never remounts, so scrolling several days over and
 * then editing a record no longer snaps the view back to "today" as a
 * side effect of the post-save remount (product ask, 2026-10-02) -
 * positioning on today now only happens on first opening the Planner or
 * clicking "Сегодня". */
export function BodyView(props: {
  workshop: Workshop;
  employees: Employee[];
  fivesystemsApiEnabled: boolean;
  /** Автообновление записей, секунд (0 - выключено). */
  refreshSec: number;
  dialogIdleSec: number;
  defaultRepairType: string;
  /** "Перейти к записи" deep link (see PlannerShell.tsx) - seeds the
   * search box and positions the date window on arrival, same as if the
   * operator had typed the ЗН number in themselves. */
  initialSearch?: string;
  initialDate?: string;
}) {
  const [instanceKey, setInstanceKey] = useState(0);
  const [currentDate, setCurrentDate] = useState(props.initialDate ?? todayIso());
  const [daysCount, setDaysCount] = useState<(typeof DAYS_OPTIONS)[number]>(21);
  // Same "survive the post-write remount" reasoning as currentDate/
  // daysCount above, for the *horizontal scroll position within* the
  // currently rendered day window (daysCount can render wider than the
  // viewport) - see MechanicalView's identical scrollLeftRef for the full
  // explanation of why this needs its own, separate fix from currentDate.
  const scrollLeftRef = useRef(0);
  // Фильтры сверху (поиск, «Вид ремонта», «Показать») живут здесь же, по той же причине: после
  // сохранения записи BodyViewInner пересоздаётся, и фильтры не должны сбрасываться. Они сбрасываются
  // только при заходе на страницу заново или кнопкой «Сбросить».
  const defaultFilter: RepairTypeFilter = REPAIR_TYPE_FILTERS.includes(props.defaultRepairType as RepairTypeFilter)
    ? (props.defaultRepairType as RepairTypeFilter)
    : "Все";
  const [search, setSearch] = useState(props.initialSearch ?? "");
  const [repairTypeFilter, setRepairTypeFilter] = useState<RepairTypeFilter>(defaultFilter);
  const [scope, setScope] = useState<BodyScope>("current");
  return (
    <BodyViewInner
      key={instanceKey}
      {...props}
      search={search}
      setSearch={setSearch}
      repairTypeFilter={repairTypeFilter}
      setRepairTypeFilter={setRepairTypeFilter}
      scope={scope}
      setScope={setScope}
      defaultFilter={defaultFilter}
      currentDate={currentDate}
      setCurrentDate={setCurrentDate}
      daysCount={daysCount}
      setDaysCount={setDaysCount}
      scrollLeftRef={scrollLeftRef}
      onWritten={() => setInstanceKey((k) => k + 1)}
    />
  );
}

function BodyViewInner({
  workshop,
  employees,
  fivesystemsApiEnabled,
  refreshSec,
  dialogIdleSec,
  initialSearch,
  search,
  setSearch,
  repairTypeFilter,
  setRepairTypeFilter,
  scope,
  setScope,
  defaultFilter,
  currentDate,
  setCurrentDate,
  daysCount,
  setDaysCount,
  scrollLeftRef,
  onWritten,
}: {
  workshop: Workshop;
  employees: Employee[];
  fivesystemsApiEnabled: boolean;
  refreshSec: number;
  dialogIdleSec: number;
  defaultRepairType: string;
  initialSearch?: string;
  search: string;
  setSearch: (value: string) => void;
  repairTypeFilter: RepairTypeFilter;
  setRepairTypeFilter: (value: RepairTypeFilter) => void;
  scope: BodyScope;
  setScope: (value: BodyScope) => void;
  /** Значение «Вида ремонта» по умолчанию (своё у пользователя): к нему возвращает «Сбросить». */
  defaultFilter: RepairTypeFilter;
  currentDate: string;
  setCurrentDate: (date: string) => void;
  daysCount: (typeof DAYS_OPTIONS)[number];
  setDaysCount: (count: (typeof DAYS_OPTIONS)[number]) => void;
  scrollLeftRef: { current: number };
  onWritten: () => void;
}) {
  // Scrolls the matched row into view once it's actually on the page - see
  // the effect right after `reload` below. A ref map (not one ref) since
  // the vertical list can be long and which row needs it isn't known until
  // `cars` loads.
  const rowRefs = useRef<Map<string, HTMLTableRowElement>>(new Map());
  const didScrollToLinkRef = useRef(false);
  // «Показ» (product ask, 2026-11-23): текущие - машины, попавшие в выбранный период (как раньше);
  // активные - все машины, чей ЗН не «Закрыт», независимо от периода; все - вообще все записи.
  const [cars, setCars] = useState<BodyCar[]>([]);
  const [dialogDraft, setDialogDraft] = useState<CarDraft | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [dialogSeq, setDialogSeq] = useState(0);
  const [stageDragError, setStageDragError] = useState<string | null>(null);

  // Dragging a tick mark shifts a date: "boundary" (between two этапы,
  // boundaryIndex = the earlier stage's index) moves that shared date and
  // cascades every later stage by the same delta; "start"/"end" instead
  // move just the very first stage's start or the very last stage's end,
  // with nothing to cascade (see computeDraggedStages). `stageDrag` is
  // the gesture in progress, `previewStages` is that one car's stage list
  // re-dated live while dragging, swapped in for rendering only
  // (committed to the server on pointerup); everything else keeps reading
  // from `cars`.
  //
  // Uses setPointerCapture on the handle that received pointerdown, with
  // onPointerMove/onPointerUp as ordinary props on that same element -
  // not document-level addEventListener wired up through a useEffect
  // keyed on stageDrag (the same fix already applied to Слесарный's own
  // drag, which stopped working reliably on repeat gestures under that
  // pattern). Pointer capture guarantees events keep reaching this
  // element regardless of where the cursor moves, so there's no
  // subscribe/cleanup lifecycle to get wrong between gestures.
  const [stageDrag, setStageDrag] = useState<{
    carId: string;
    kind: "boundary" | "start" | "end";
    boundaryIndex: number;
    pointerId: number;
    startMouseX: number;
    originalStages: BodyCarStage[];
  } | null>(null);
  const [previewStages, setPreviewStages] = useState<{ carId: string; stages: BodyCarStage[] } | null>(null);
  // A drag ends with a mouseup over the same .planner-body-bar-area that
  // also opens the edit dialog on click - the browser fires a click right
  // after, which without this would pop the dialog open on every drag.
  const justDraggedRef = useRef(false);

  const days = useMemo(() => Array.from({ length: daysCount }, (_, i) => addDaysIso(currentDate, i)), [currentDate, daysCount]);
  const windowStart = days[0];
  const windowEnd = days[days.length - 1];

  const reload = () => {
    bodyCarsApi
      .list(workshop.id)
      .then(setCars)
      .catch(() => setCars([]));
  };

  useEffect(reload, [workshop.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Автообновление: открыт диалог или тянут границу этапа - пропускаем, сотрудника не дёргаем.
  const refreshing = useAutoRefresh({
    intervalSec: refreshSec,
    busy: dialogOpen || stageDrag !== null,
    refresh: () =>
      bodyCarsApi
        .list(workshop.id)
        .then((fresh) => setCars((prev) => (JSON.stringify(prev) === JSON.stringify(fresh) ? prev : fresh))),
  });

  // "Перейти к записи" deep link (per product ask, 2026-10-01): once cars
  // have loaded, scroll the matched row into view - `initialDate` already
  // put its bar inside the visible date window on the very first render
  // (see useState above), so this only needs to handle the vertical list
  // position. Runs once per mount (didScrollToLinkRef), not on every later
  // `cars` refresh (e.g. after an edit elsewhere triggers a reload).
  useEffect(() => {
    if (!initialSearch || didScrollToLinkRef.current || cars.length === 0) return;
    const match = cars.find((car) => carMatches(car, initialSearch));
    if (match) {
      rowRefs.current.get(match.id)?.scrollIntoView({ behavior: "smooth", block: "center" });
      didScrollToLinkRef.current = true;
    }
  }, [cars, initialSearch]);

  const todayStr = todayIso();
  const hasSearch = search.trim().length > 0;
  // "Вид ремонта" - a hard filter (unlike search below, which dims rather
  // than hides): a car whose linked ЗН doesn't match the selected bucket
  // is dropped before the date-window/search logic ever sees it.
  const repairFilteredCars = cars.filter((car) => carMatchesRepairTypeFilter(car, repairTypeFilter));
  // Обычные (попавшие в текущее окно дат) машины видны всегда; машины ВНЕ
  // окна показываются, только если сейчас идёт поиск и они ему
  // соответствуют - product ask: искать нужно по всем периодам, но сам
  // график/окно дат при этом двигать не надо.
  const visibleCars = repairFilteredCars
    .filter((car) => {
      if (scope === "all") return true;
      if (scope === "active") return car.work_order_status !== CLOSED_ORDER_STATUS;
      const span = carDisplaySpan(car);
      const inWindow = !span || (span.start <= windowEnd && span.end >= windowStart);
      if (inWindow) return true;
      return hasSearch && carMatches(car, search);
    })
    .sort((a, b) => compareCars(a, b, todayStr));

  // Каждое открытие - новый экземпляр диалога (новый key), иначе «Отмена» оставляла бы
  // правки в форме и при повторном открытии той же машины они снова были бы видны.
  const openCreate = (arriveDate: string) => {
    setDialogDraft(emptyCarDraft(arriveDate));
    setDialogSeq((n) => n + 1);
    setDialogOpen(true);
  };
  const openEdit = (car: BodyCar) => {
    setDialogDraft(carToDraft(car));
    setDialogSeq((n) => n + 1);
    setDialogOpen(true);
  };
  const closeDialog = () => setDialogOpen(false);

  const save = async (write: BodyCarWrite) => {
    if (dialogDraft?.carId) {
      await bodyCarsApi.update(dialogDraft.carId, write);
    } else {
      await bodyCarsApi.create(workshop.id, write);
    }
    onWritten();
  };

  const remove = async () => {
    if (dialogDraft?.carId) await bodyCarsApi.remove(dialogDraft.carId);
    onWritten();
  };

  const changeStatus = async (car: BodyCar, status: string) => {
    await bodyCarsApi.update(car.id, {
      work_order_id: car.work_order_id,
      car_description: car.car_description,
      vin: car.vin,
      plate: car.plate,
      client_name: car.client_name,
      phone: car.phone,
      work_description: car.work_description,
      status,
      on_site: car.on_site,
      stages: car.stages.map((s) => ({
        stage_name: s.stage_name,
        note: s.note,
        start_date: s.start_date,
        end_date: s.end_date,
        employee_id: s.employee_id,
      })),
    });
    onWritten();
  };

  const computeDraggedStages = (deltaDays: number, drag: NonNullable<typeof stageDrag>): BodyCarStage[] => {
    const { kind, boundaryIndex, originalStages } = drag;

    if (kind === "start") {
      // Moving the very first stage's start is "when does the car arrive" -
      // shift every stage (including this one's own end) by the same
      // delta so the whole plan slides together, matching the dialog's
      // same-index-0 handling (BodyCarDialog's updateStageStart) instead
      // of just overlapping stage 1.
      return originalStages.map((stage) => ({
        ...stage,
        start_date: addDaysIso(stage.start_date, deltaDays),
        end_date: addDaysIso(stage.end_date, deltaDays),
      }));
    }

    if (kind === "end") {
      const lastIndex = originalStages.length - 1;
      const last = originalStages[lastIndex];
      let newEnd = addDaysIso(last.end_date, deltaDays);
      if (newEnd < last.start_date) newEnd = last.start_date; // can't push before its own start
      return originalStages.map((stage, i) => (i === lastIndex ? { ...stage, end_date: newEnd } : stage));
    }

    const before = originalStages[boundaryIndex];
    const after = originalStages[boundaryIndex + 1];
    // Can't drag the boundary earlier than the stage-before's own start -
    // product brief: "нельзя сделать раньше чем у него черточка начала".
    const minBoundary = before.start_date;
    let newBoundary = addDaysIso(after.start_date, deltaDays);
    if (newBoundary < minBoundary) newBoundary = minBoundary;
    const appliedDelta = diffDaysIso(after.start_date, newBoundary);

    return originalStages.map((stage, i) => {
      if (i === boundaryIndex) return { ...stage, end_date: addDaysIso(newBoundary, -1) };
      if (i > boundaryIndex) {
        return { ...stage, start_date: addDaysIso(stage.start_date, appliedDelta), end_date: addDaysIso(stage.end_date, appliedDelta) };
      }
      return stage;
    });
  };

  const startStageDrag = (
    e: React.PointerEvent<HTMLDivElement>,
    car: BodyCar,
    kind: "boundary" | "start" | "end",
    boundaryIndex: number,
  ) => {
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    setStageDrag({
      carId: car.id,
      kind,
      boundaryIndex,
      pointerId: e.pointerId,
      startMouseX: e.clientX,
      originalStages: car.stages,
    });
  };

  const handleStageDragMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!stageDrag || e.pointerId !== stageDrag.pointerId) return;
    const deltaDays = Math.round((e.clientX - stageDrag.startMouseX) / DAY_WIDTH);
    setPreviewStages({ carId: stageDrag.carId, stages: computeDraggedStages(deltaDays, stageDrag) });
  };

  const handleStageDragUp = async (e: React.PointerEvent<HTMLDivElement>) => {
    if (!stageDrag || e.pointerId !== stageDrag.pointerId) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);

    const deltaDays = Math.round((e.clientX - stageDrag.startMouseX) / DAY_WIDTH);
    const drag = stageDrag;
    setStageDrag(null);
    if (deltaDays === 0) {
      setPreviewStages(null);
      return;
    }
    justDraggedRef.current = true;
    setTimeout(() => {
      justDraggedRef.current = false;
    }, 50);
    const finalStages = computeDraggedStages(deltaDays, drag);
    const car = cars.find((c) => c.id === drag.carId);
    if (car) {
      try {
        await bodyCarsApi.update(drag.carId, {
          work_order_id: car.work_order_id,
          car_description: car.car_description,
          vin: car.vin,
          plate: car.plate,
          client_name: car.client_name,
          phone: car.phone,
          work_description: car.work_description,
          status: car.status,
          on_site: car.on_site,
          stages: finalStages.map((s) => ({
            stage_name: s.stage_name,
            note: s.note,
            start_date: s.start_date,
            end_date: s.end_date,
            employee_id: s.employee_id,
          })),
        });
        onWritten();
        return;
      } catch (err) {
        // Without this, a rejected save (e.g. an invalid resulting order)
        // left previewStages showing the dragged-to position forever,
        // since nothing after the throwing await ever ran - the graph
        // looked moved while the saved record (and the edit dialog) never
        // changed at all.
        setStageDragError(err instanceof Error ? err.message : "Не удалось сохранить перенос этапа");
        setTimeout(() => setStageDragError(null), 4000);
      }
    }
    setPreviewStages(null);
  };

  const stagesFor = (car: BodyCar): BodyCarStage[] =>
    previewStages && previewStages.carId === car.id ? previewStages.stages : car.stages;

  const tableWidth = days.length * DAY_WIDTH;

  return (
    <div className="planner-flex-col">
      <RefreshBadge visible={refreshing} />
      <div className="planner-toolbar">
        <div className="grp">
          <button type="button" onClick={() => setCurrentDate(addDaysIso(currentDate, -1))}>
            ‹
          </button>
          <button type="button" onClick={() => setCurrentDate(todayStr)}>
            Сегодня
          </button>
          <button type="button" onClick={() => setCurrentDate(addDaysIso(currentDate, 1))}>
            ›
          </button>
          <DateInput value={currentDate} onChange={(iso) => iso && setCurrentDate(iso)} />
        </div>
        <div className="grp">
          <select value={daysCount} onChange={(e) => setDaysCount(Number(e.target.value) as (typeof DAYS_OPTIONS)[number])}>
            {DAYS_OPTIONS.map((n) => (
              <option key={n} value={n}>
                {n} дн.
              </option>
            ))}
          </select>
        </div>
        <div className="grp">
          <label htmlFor="body-repair-type-filter" className="planner-repair-filter-label">
            Вид ремонта
          </label>
          <select
            id="body-repair-type-filter"
            value={repairTypeFilter}
            onChange={(e) => setRepairTypeFilter(e.target.value as RepairTypeFilter)}
          >
            {REPAIR_TYPE_FILTERS.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
        </div>
        <div className="grp">
          <label htmlFor="body-scope-filter" className="planner-repair-filter-label">
            Показать
          </label>
          <select id="body-scope-filter" value={scope} onChange={(e) => setScope(e.target.value as BodyScope)}>
            {BODY_SCOPES.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
        <div className="grp planner-search-grp">
          <input type="search" placeholder="Поиск автомобиля" value={search} onChange={(e) => setSearch(e.target.value)} />
          <button
            type="button"
            onClick={() => {
              setSearch("");
              setRepairTypeFilter(defaultFilter);
              setScope("current");
            }}
          >
            Сбросить
          </button>
        </div>
        <div className="grp" style={{ marginLeft: "auto" }}>
          <button type="button" className="admin-btn admin-btn-primary" onClick={() => openCreate(currentDate)}>
            Записать
          </button>
        </div>
      </div>

      {stageDragError && <p className="admin-form-error">{stageDragError}</p>}

      <div
        className="tw"
        ref={(el) => {
          // Restores whatever horizontal scroll position the operator had
          // the instant this container (re)mounts - see scrollLeftRef's
          // own comment.
          if (el) el.scrollLeft = scrollLeftRef.current;
        }}
        onScroll={(e) => {
          scrollLeftRef.current = e.currentTarget.scrollLeft;
        }}
      >
        <table className="bt" style={{ width: CAR_COL_WIDTH + tableWidth }}>
          <thead>
            <tr>
              <th className="hcar">
                Список автомобилей в цеху
                <span className="cnt">{visibleCars.length} из {repairFilteredCars.length}</span>
              </th>
              {days.map((day) => (
                <th key={day} className={day === todayStr ? "today" : ""} style={{ width: DAY_WIDTH }}>
                  {formatShortDay(day)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visibleCars.map((car) => {
              const span = carDisplaySpan(car);
              const dim = search.trim() && !carMatches(car, search);
              return (
                <tr
                  key={car.id}
                  ref={(el) => {
                    if (el) rowRefs.current.set(car.id, el);
                    else rowRefs.current.delete(car.id);
                  }}
                  className={dim ? "planner-job-dim" : ""}
                  style={{ borderLeft: `7px solid ${car.color}` }}
                >
                  <td className="carc" onClick={() => openEdit(car)}>
                    <div className="l1">
                      <span className="order">{car.work_order_number ?? "—"}</span>
                      <div className="stwrap">
                        <select
                          className="stsel"
                          value={car.status}
                          onClick={(e) => e.stopPropagation()}
                          onChange={(e) => changeStatus(car, e.target.value)}
                        >
                          {CAR_STATUSES.map((s) => (
                            <option key={s} value={s}>
                              {s}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                    {(car.is_internal || car.on_site) && (
                      <div className="planner-body-flags">
                        {car.is_internal && (
                          <span className="planner-body-insurance">Страховой</span>
                        )}
                        {car.on_site && <span className="planner-body-onsite">На территории</span>}
                      </div>
                    )}
                    <div className="model" title={car.car_description ?? undefined}>
                      {car.car_description || "—"}
                    </div>
                    {car.work_description && <div className="dates">{car.work_description}</div>}
                    {span && (
                      <div className="dates">
                        <b>
                          {formatShortDate(span.start)} → {formatShortDate(span.end)}
                        </b>{" "}
                        · {diffDaysIso(span.start, span.end) + 1} дн.
                      </div>
                    )}
                  </td>
                  <td colSpan={days.length} style={{ padding: 0 }}>
                    <div
                      className="planner-body-bar-area"
                      // Fills the row's actual height (driven by .carc's
                      // content, which can run to 4 lines) instead of a
                      // fixed 40px - otherwise a taller .carc cell stretches
                      // the <tr> while this bar area stays short, leaving
                      // dead space at the bottom of the graph cell that
                      // makes that row's bar look shifted relative to the
                      // car-info column next to it. globals.css floors it
                      // at 40px so a short .carc doesn't shrink the bar.
                      style={{ width: tableWidth, height: "100%" }}
                      onClick={() => {
                        if (justDraggedRef.current) return;
                        openEdit(car);
                      }}
                    >
                      {isSpecialStatus(car.status)
                        ? // "Согласование"/"Готова к выдаче" - один статичный
                          // бледный отрезок на весь ±3-месячный диапазон
                          // (span уже посчитан через carDisplaySpan выше),
                          // без ручек перетаскивания - этапы тут не
                          // отслеживаются день-в-день.
                          (() => {
                            if (!span) return null;
                            const left = diffDaysIso(windowStart, span.start) * DAY_WIDTH;
                            const width = (diffDaysIso(span.start, span.end) + 1) * DAY_WIDTH - 2;
                            const clampedLeft = Math.max(left, 0);
                            const clampedWidth = Math.min(left + width, tableWidth) - clampedLeft;
                            if (clampedWidth <= 0) return null;
                            return (
                              <div
                                className="planner-body-segment"
                                style={{ left: clampedLeft, width: clampedWidth, background: specialStatusColor(car.status) }}
                                title={car.status}
                              >
                                <span className="planner-body-segment-stage">{car.status}</span>
                              </div>
                            );
                          })()
                        : groupOverlappingStages(stagesFor(car)).map((group, groupIndex, groups) => {
                            const left = diffDaysIso(windowStart, group.start) * DAY_WIDTH;
                            const width = (diffDaysIso(group.start, group.end) + 1) * DAY_WIDTH - 2;
                            const hasNextGroup = groupIndex < groups.length - 1;
                            const isFirstGroup = groupIndex === 0;
                            const isLastGroup = groupIndex === groups.length - 1;
                            // Clamp to the visible window on both sides, not
                            // just the left edge - otherwise a segment/handle
                            // for a scrolled-off day still draws a sliver at
                            // (or past) the grid's edge instead of disappearing.
                            const clampedLeft = Math.max(left, 0);
                            const clampedWidth = Math.min(left + width, tableWidth) - clampedLeft;
                            const boundaryX = left + width;
                            const startHandleVisible = left >= 0 && left <= tableWidth;
                            const boundaryHandleVisible = boundaryX >= 0 && boundaryX <= tableWidth;
                            const notes = group.stages.map((s) => s.note).filter((n): n is string => Boolean(n));
                            return (
                              <div key={group.stages[0].id}>
                                {clampedWidth > 0 && (
                                  <div
                                    className="planner-body-segment"
                                    style={{ left: clampedLeft, width: clampedWidth, background: car.color }}
                                    title={`${group.label}${notes.length ? " · " + notes.join(", ") : ""}${group.employeeName ? " · " + group.employeeName : ""}`}
                                  >
                                    <span className="planner-body-segment-stage">{group.label}</span>
                                    {group.employeeName && (
                                      <span className="planner-body-segment-employee">{group.employeeName}</span>
                                    )}
                                  </div>
                                )}
                                {/* Торцевые ручки - край самого первого и
                                    самого последнего этапа тоже можно тянуть,
                                    не только границы между слитыми группами.
                                    Each is guarded the same way as the
                                    segment above, so a handle for a day
                                    outside the visible window disappears
                                    with it. */}
                                {isFirstGroup && startHandleVisible && (
                                  <div
                                    className="planner-body-boundary"
                                    style={{ left }}
                                    onPointerDown={(e) => startStageDrag(e, car, "start", -1)}
                                    onPointerMove={handleStageDragMove}
                                    onPointerUp={handleStageDragUp}
                                    onPointerCancel={handleStageDragUp}
                                  />
                                )}
                                {hasNextGroup && boundaryHandleVisible && (
                                  <div
                                    className="planner-body-boundary"
                                    style={{ left: boundaryX }}
                                    onPointerDown={(e) => startStageDrag(e, car, "boundary", group.lastIndex)}
                                    onPointerMove={handleStageDragMove}
                                    onPointerUp={handleStageDragUp}
                                    onPointerCancel={handleStageDragUp}
                                  />
                                )}
                                {isLastGroup && boundaryHandleVisible && (
                                  <div
                                    className="planner-body-boundary"
                                    style={{ left: boundaryX }}
                                    onPointerDown={(e) => startStageDrag(e, car, "end", group.lastIndex)}
                                    onPointerMove={handleStageDragMove}
                                    onPointerUp={handleStageDragUp}
                                    onPointerCancel={handleStageDragUp}
                                  />
                                )}
                              </div>
                            );
                          })}
                    </div>
                  </td>
                </tr>
              );
            })}
            {visibleCars.length === 0 && (
              <tr>
                <td colSpan={days.length + 1} className="emptyrow">
                  Ничего не найдено
                </td>
              </tr>
            )}
            <tr className="newrow">
              <td className="carc" onClick={() => openCreate(currentDate)}>
                ＋ Новая машина — кликните, чтобы записать
              </td>
              {days.map((day) => (
                <td key={day} onClick={() => openCreate(day)} />
              ))}
            </tr>
          </tbody>
        </table>
      </div>

      <BodyCarDialog
        key={`${dialogSeq}-${dialogDraft?.carId ?? "new"}`}
        open={dialogOpen}
        draft={dialogDraft}
        employees={employees}
        workshopId={workshop.id}
        fivesystemsApiEnabled={fivesystemsApiEnabled}
        idleSec={dialogIdleSec}
        onClose={closeDialog}
        onSave={save}
        onDelete={remove}
      />
    </div>
  );
}
