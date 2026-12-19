import { getMirrorStatus } from "@/lib/backend-api";

/** Strip over every page of the local mirror (MIRROR_MODE=true): view-only copy, refreshed every 10 minutes. */
export async function MirrorBanner() {
  if (process.env.SHADOW_MODE === "true") {
    // Теневой сервер (репетиция переезда): записи можно делать, но внешних действий нет, а база
    // загружена копией рабочей и при перезагрузке теневой базы пропадёт.
    return (
      <div className="mirror-banner">
        ТЕНЕВАЯ КОПИЯ (репетиция): это не рабочий сайт. Изменения здесь пропадут при перезагрузке копии, звонки, 1С и
        расшифровка не работают. Рабочие данные вносите на autoserviceaisolution.ru.
      </div>
    );
  }
  if (process.env.MIRROR_MODE !== "true") return null;
  let refreshed = "";
  try {
    const status = await getMirrorStatus();
    if (status.refreshed_at) {
      refreshed = new Date(status.refreshed_at).toLocaleString("ru-RU", {
        timeZone: "Europe/Moscow",
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    }
  } catch {
    // the banner must never break the page
  }
  return (
    <div className="mirror-banner">
      ЗЕРКАЛО: только просмотр. Данные обновляются раз в 10 минут{refreshed ? ` (последнее обновление ${refreshed})` : ""}.
      Вносить изменения нужно на рабочем сайте autoserviceaisolution.ru.
    </div>
  );
}
