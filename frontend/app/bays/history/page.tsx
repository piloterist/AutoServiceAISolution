import { BayHistoryView } from "@/components/bays/BayHistoryView";
import { ROLE_ADMIN } from "@/lib/auth";
import { roleHasFlag } from "@/lib/backend-api";
import { getCurrentUserFresh } from "@/lib/session";

// Never statically prerendered - the page depends on the logged-in user.
export const dynamic = "force-dynamic";

export default async function BayHistoryPage({
  searchParams,
}: {
  searchParams: Promise<{
    bay?: string;
    name?: string;
    job?: string;
    // Заказ-наряд (кнопка «Фото» в его карточке): его заезды без выбора дат.
    order?: string;
    number?: string;
    // Пришли из листа «Ошибки»: день ошибки, заезд для подсветки и «назад к ошибкам».
    date?: string;
    event?: string;
    from?: string;
  }>;
}) {
  const { bay, name, job, order, number, date, event, from } = await searchParams;
  const user = await getCurrentUserFresh();
  const canArchive = user ? await roleHasFlag(user.role, "video_archive") : false;
  return (
    <div className="wide-page">
      <BayHistoryView
        isAdmin={user?.role === ROLE_ADMIN}
        canArchive={canArchive}
        bayId={bay ?? null}
        bayName={name ?? null}
        jobId={job ?? null}
        orderId={order ?? null}
        orderNumber={number ?? null}
        initialDate={date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : undefined}
        focusEventId={event ?? null}
        fromErrors={from === "errors"}
      />
    </div>
  );
}
