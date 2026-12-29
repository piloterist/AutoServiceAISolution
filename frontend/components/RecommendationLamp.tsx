"use client";

import { AdminModal } from "@/components/settings/AdminModal";
import { RecommendationsPanel, useRecommendations } from "@/components/RecommendationsPanel";
import type { RecommendationState } from "@/lib/backend-api";
import { useState } from "react";

const LAMP_TITLE: Record<RecommendationState, string> = {
  none: "Рекомендаций по автомобилю нет",
  stale: "Рекомендации есть, но актуальных нет",
  actual: "Есть актуальные рекомендации",
};

/** Событие переключения закладки в карточке ЗН (слушает WorkOrderLineTabs). */
export const OPEN_RECOMMENDATIONS_EVENT = "wo-open-recommendations";

/** «Лампочка» рекомендаций автомобиля заказ-наряда: серая - рекомендаций нет, жёлтая - есть, но нет
 * актуальных, зелёная - есть актуальные. В карточке ЗН клик открывает закладку «Рекомендации»,
 * в списке (inCard=false) - окно со списком. */
export function RecommendationLamp({
  workOrderId,
  state,
  compact = false,
  inCard = false,
}: {
  workOrderId: string;
  state: RecommendationState | undefined;
  compact?: boolean;
  inCard?: boolean;
}) {
  const lamp = state ?? "none";
  const [open, setOpen] = useState(false);
  const { data, error } = useRecommendations(workOrderId, open);

  return (
    <>
      <button
        type="button"
        className={`rec-lamp rec-lamp--${lamp}${compact ? " rec-lamp--compact" : ""}`}
        title={LAMP_TITLE[lamp]}
        aria-label={LAMP_TITLE[lamp]}
        disabled={lamp === "none"}
        onClick={(event) => {
          event.stopPropagation();
          if (inCard) window.dispatchEvent(new Event(OPEN_RECOMMENDATIONS_EVENT));
          else setOpen(true);
        }}
        onDoubleClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.stopPropagation()}
      />
      {!inCard && (
        <AdminModal
          open={open}
          wide
          className="rec-modal"
          title={`Рекомендации${data?.vehicle_description ? `: ${data.vehicle_description}` : ""}`}
          onClose={() => setOpen(false)}
          headerActions={
            <button type="button" className="admin-btn" onClick={() => setOpen(false)}>
              Закрыть
            </button>
          }
        >
          <RecommendationsPanel data={data} error={error} />
        </AdminModal>
      )}
    </>
  );
}
