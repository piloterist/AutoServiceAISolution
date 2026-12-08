"use client";

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { useWorkshops, workshopLabel } from "@/components/crm/WorkshopsContext";
import type { LineCallEvent } from "@/lib/backend-api";

/** Ручные правки звонка во вкладках «Звонки» и «Конверсия звонков» (product ask, 2026-12-08):
 * цех из справочника и галка «Целевой». Бэкенд пишет изменение в журнал, а конверсия берёт
 * цех и галку именно отсюда. Правки хранятся здесь (patches), чтобы строка обновилась сразу, не
 * перезагружая список; `version` растёт после каждой правки - по нему конверсия пересчитывается. */
type CallPatch = {
  workshop_id?: string | null;
  workshop_label?: string | null;
  workshop_manual?: boolean;
  is_target?: boolean;
};

type CallEditValue = {
  editable: boolean;
  patches: Record<string, CallPatch>;
  version: number;
  save: (callId: string, body: { workshop_id?: string; is_target?: boolean }) => Promise<void>;
};

const CallEditContext = createContext<CallEditValue>({
  editable: false,
  patches: {},
  version: 0,
  save: async () => {},
});

export function CallEditProvider({ children }: { children: ReactNode }) {
  const [patches, setPatches] = useState<Record<string, CallPatch>>({});
  const [version, setVersion] = useState(0);

  const save = useCallback(async (callId: string, body: { workshop_id?: string; is_target?: boolean }) => {
    const res = await fetch(`/api/telephony/calls/${callId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const out = (await res.json()) as {
      workshop_id: string | null;
      workshop_label: string | null;
      workshop_manual: boolean;
      is_target: boolean;
    };
    setPatches((prev) => ({
      ...prev,
      [callId]: {
        workshop_id: out.workshop_id,
        workshop_label: out.workshop_label,
        workshop_manual: out.workshop_manual,
        is_target: out.is_target,
      },
    }));
    setVersion((v) => v + 1);
  }, []);

  const value = useMemo(() => ({ editable: true, patches, version, save }), [patches, version, save]);
  return <CallEditContext.Provider value={value}>{children}</CallEditContext.Provider>;
}

/** Растёт после каждой ручной правки звонка - по нему вкладка «Конверсия» пересчитывается. */
export function useCallEditVersion(): number {
  return useContext(CallEditContext).version;
}

/** Звонок с наложенными ручными правками (если они были в этой сессии). */
export function withCallPatch(event: LineCallEvent, patches: Record<string, CallPatch>): LineCallEvent {
  const patch = patches[event.call_id];
  return patch ? { ...event, ...patch } : event;
}

export function useCallPatches(): Record<string, CallPatch> {
  return useContext(CallEditContext).patches;
}

function useSave(event: LineCallEvent) {
  const { editable, save } = useContext(CallEditContext);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (body: { workshop_id?: string; is_target?: boolean }) => {
    setBusy(true);
    setError(null);
    try {
      await save(event.call_id, body);
    } catch {
      setError("Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  };
  return { editable, busy, error, run };
}

/** «Цех» звонка: выбор из справочника цехов. Правка вручную помечается ✎ и не перезаписывается
 * пересчётом цехов и повторным импортом. */
export function WorkshopCell({ event }: { event: LineCallEvent }) {
  const workshops = useWorkshops();
  const patches = useCallPatches();
  const merged = withCallPatch(event, patches);
  const { editable, busy, error, run } = useSave(event);

  if (!editable || workshops.length === 0) return <>{merged.workshop_label ?? "—"}</>;

  return (
    <span className="call-workshop-cell">
      <select
        className="telephony-col-filter"
        value={merged.workshop_id ?? ""}
        disabled={busy}
        aria-label="Цех звонка"
        onChange={(e) => {
          if (e.target.value) void run({ workshop_id: e.target.value });
        }}
      >
        {!merged.workshop_id && <option value="">—</option>}
        {workshops.map((workshop) => (
          <option key={workshop.id} value={workshop.id}>
            {workshopLabel(workshop)}
          </option>
        ))}
      </select>
      {merged.workshop_manual && (
        <span className="call-manual-mark" title="Цех выбран вручную: пересчёт цехов его не меняет">
          ✎
        </span>
      )}
      {error && <span className="admin-form-error">{error}</span>}
    </span>
  );
}

/** Галка «Целевой»: в конверсию идут только целевые звонки. Ставится сама после распознавания
 * темы; здесь её можно снять и поставить, и после этого автоматика её не трогает. */
export function TargetCell({ event }: { event: LineCallEvent }) {
  const patches = useCallPatches();
  const merged = withCallPatch(event, patches);
  const { editable, busy, error, run } = useSave(event);

  if (!editable) return <>{merged.is_target ? "Да" : "—"}</>;

  return (
    <span className="call-target-cell">
      <input
        type="checkbox"
        checked={Boolean(merged.is_target)}
        disabled={busy}
        aria-label="Целевой звонок"
        title="Целевой звонок: учитывается в конверсии"
        onChange={(e) => void run({ is_target: e.target.checked })}
      />
      {error && <span className="admin-form-error">{error}</span>}
    </span>
  );
}
