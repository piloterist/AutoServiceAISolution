import { ArchiveView } from "@/components/bays/ArchiveView";
import { ROLE_ADMIN } from "@/lib/auth";
import { roleHasFlag } from "@/lib/backend-api";
import { getCurrentUserFresh } from "@/lib/session";

// Never statically prerendered - the page depends on the logged-in user.
export const dynamic = "force-dynamic";

/** Видеоархив бокса: запись камеры за последние дни. Право - галка «Видеоархив» у роли. */
export default async function BayArchivePage({
  searchParams,
}: {
  searchParams: Promise<{ bay?: string; name?: string; at?: string }>;
}) {
  const { bay, name, at } = await searchParams;
  const user = await getCurrentUserFresh();
  const allowed = user ? await roleHasFlag(user.role, "video_archive") : false;
  if (!allowed || !bay) {
    return (
      <div className="wide-page">
        <div className="card">
          <h1 className="planner-title">Видео</h1>
          <p>{bay ? "У вашей роли нет права на видеоархив." : "Откройте видео из карточки бокса."}</p>
        </div>
      </div>
    );
  }
  const epoch = at && /^\d{9,11}$/.test(at) ? Number(at) : null;
  return (
    <div className="wide-page">
      <ArchiveView bayId={bay} bayName={name ?? null} initialEpoch={epoch} isAdmin={user?.role === ROLE_ADMIN} />
    </div>
  );
}
