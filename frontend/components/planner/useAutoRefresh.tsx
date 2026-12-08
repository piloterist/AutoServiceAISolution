"use client";

import { useEffect, useRef, useState } from "react";

/** Сколько минимум показывать «Обновление…»: запрос идёт доли секунды, а надпись должна быть заметна. */
const MIN_VISIBLE_MS = 1200;

/**
 * Периодически подтягивает данные планировщика, не трогая то, с чем работает сотрудник.
 *
 * - `intervalSec` <= 0 - выключено (параметр «Автообновление планировщика» в Настройках).
 * - `busy` - открыт диалог записи или идёт перетаскивание: в это время обновление
 *   пропускается, ничего не закрывается и не дёргается; следующая попытка - через интервал.
 * - Вкладка в фоне (document.hidden) - тоже пропускаем, а при возврате на вкладку обновляем сразу.
 * - `refresh` должен вернуть промис и при ошибке сети НЕ очищать данные: старые остаются на экране.
 *
 * Возвращает `refreshing` - показывать надпись «Обновление…».
 */
export function useAutoRefresh(opts: {
  intervalSec: number;
  busy: boolean;
  refresh: () => Promise<unknown>;
}): boolean {
  const { intervalSec, busy } = opts;
  const [refreshing, setRefreshing] = useState(false);
  // Свежие значения для таймера: он создаётся один раз на интервал, а не на каждый рендер.
  const busyRef = useRef(busy);
  const refreshRef = useRef(opts.refresh);
  const runningRef = useRef(false);
  busyRef.current = busy;
  refreshRef.current = opts.refresh;

  useEffect(() => {
    if (!(intervalSec > 0)) return;
    let cancelled = false;

    const run = async () => {
      if (cancelled || runningRef.current || busyRef.current || document.hidden) return;
      runningRef.current = true;
      setRefreshing(true);
      const startedAt = Date.now();
      try {
        await refreshRef.current();
      } catch {
        // Сеть моргнула: оставляем то, что уже на экране, попробуем в следующий раз.
      } finally {
        const rest = Math.max(0, MIN_VISIBLE_MS - (Date.now() - startedAt));
        setTimeout(() => {
          runningRef.current = false;
          if (!cancelled) setRefreshing(false);
        }, rest);
      }
    };

    const timer = setInterval(run, intervalSec * 1000);
    const onVisible = () => {
      if (!document.hidden) void run();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalSec]);

  return refreshing;
}

/** Плашка «Обновление…» сверху экрана (position: fixed - ничего на странице не сдвигает). */
export function RefreshBadge({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <div className="planner-refresh-badge" role="status" aria-live="polite">
      Обновление…
    </div>
  );
}

const IDLE_EVENTS = ["keydown", "pointerdown", "wheel", "input", "touchstart"] as const;

/**
 * Невидимый «сторож» открытой записи: если за `idleSec` секунд в окне не было ни нажатий клавиш,
 * ни кликов, ни прокрутки - вызывает `onIdle` (сохранить, если менялось, и закрыть). `busy`
 * (идёт запрос, открыт вопрос «Удалить?») откладывает отсчёт. idleSec <= 0 или active=false - не работает.
 */
export function IdleWatcher({
  active,
  idleSec,
  busy,
  onIdle,
}: {
  active: boolean;
  idleSec: number;
  busy: boolean;
  onIdle: () => void;
}) {
  const onIdleRef = useRef(onIdle);
  const busyRef = useRef(busy);
  onIdleRef.current = onIdle;
  busyRef.current = busy;

  useEffect(() => {
    if (!active || !(idleSec > 0)) return;
    let timer: ReturnType<typeof setTimeout>;
    const arm = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (busyRef.current) return arm();
        onIdleRef.current();
        arm(); // если сохранить не вышло (окно осталось с ошибкой) - попробуем ещё через интервал
      }, idleSec * 1000);
    };
    arm();
    IDLE_EVENTS.forEach((name) => document.addEventListener(name, arm, true));
    return () => {
      clearTimeout(timer);
      IDLE_EVENTS.forEach((name) => document.removeEventListener(name, arm, true));
    };
  }, [active, idleSec]);

  return null;
}
