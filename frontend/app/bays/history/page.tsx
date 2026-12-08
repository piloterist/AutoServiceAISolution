import { BayHistoryView } from "@/components/bays/BayHistoryView";

// Never statically prerendered - the page depends on the logged-in user.
export const dynamic = "force-dynamic";

export default async function BayHistoryPage({
  searchParams,
}: {
  searchParams: Promise<{
    bay?: string;
    name?: string;
    job?: string;
    // Пришли из листа «Ошибки»: день ошибки, заезд для подсветки и «назад к ошибкам».
    date?: string;
    event?: string;
    from?: string;
  }>;
}) {
  const { bay, name, job, date, event, from } = await searchParams;
  return (
    <div className="wide-page">
      <BayHistoryView
        bayId={bay ?? null}
        bayName={name ?? null}
        jobId={job ?? null}
        initialDate={date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : undefined}
        focusEventId={event ?? null}
        fromErrors={from === "errors"}
      />
    </div>
  );
}
