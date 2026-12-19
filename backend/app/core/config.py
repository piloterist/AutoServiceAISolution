"""Environment-based application settings.

All configuration comes from environment variables (optionally loaded from a
local .env file for development). Nothing client-specific is hardcoded here:
per-deployment differences (which client, which modules are enabled, which
API token, which database) all flow in through the environment so the same
codebase/image can be deployed for any client instance.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # General
    app_name: str = "AutoService Platform API"
    environment: str = "development"
    log_level: str = "INFO"

    # Database
    database_url: str
    # Optional override used only by the test suite; falls back to
    # `database_url` with a `_test` suffix when not provided.
    test_database_url: str | None = None

    # Integration API
    api_token: str

    # Local mirror (2026-12-19): a read-only copy of the site on the service server, fed by a
    # periodic refresh of the database. In this mode every background job is off (telephony,
    # transcription, 1C relay, planner relays - they would double the work and spend money) and
    # every request that changes data is refused (only the login stays). Off by default: the
    # production backend never sets MIRROR_MODE.
    mirror_mode: bool = False
    # Written by the refresher after every successful refresh; the mirror banner shows its time.
    mirror_status_file: str = "/mirror/status.json"
    # Shadow mode (2026-12-19): the real backend running on the local server next to the cloud one,
    # with its own writable database. No background jobs and no outgoing requests except reads from
    # Yandex (see app/core/shadow.py). Off by default; the production backend never sets it.
    shadow_mode: bool = False

    # File storage (2026-12-19, move to the local server). Files (bay snapshots, call audio and
    # transcripts, lead photos) are written to Yandex.Disk. Modes:
    #   yandex - as always (default; the local folder is ignored);
    #   dual   - every new file ALSO goes to STORAGE_LOCAL_DIR; reads stay on Yandex.Disk, the local
    #            copy is only a fallback when Yandex.Disk fails;
    #   local  - reads look in STORAGE_LOCAL_DIR first, then Yandex.Disk (the mirror site, and later
    #            the server as the main place). Paths in the database never change, so every
    #            switch is reversible by flipping this value.
    storage_mode: str = "yandex"
    storage_local_dir: str | None = None

    # CORS - comma separated list of allowed origins
    cors_origins: str = "http://localhost:3000"

    # Optional module: Yandex.Disk relay.
    #
    # Fallback ingestion path for environments where 1C's outbound network is
    # firewalled against reaching this backend directly (seen with the
    # Pan Motors / 5Systems hosting: outbound HTTPS to arbitrary "cloud
    # hosting" IP ranges is blocked, but general internet - including
    # Yandex's own infrastructure - is not). When enabled, 1C uploads its
    # export JSON to a folder on Yandex.Disk via WebDAV instead of calling
    # this API directly; this backend polls that folder, imports any new
    # file through the exact same `process_work_order_import` path as the
    # direct API, and moves the file to a "processed" subfolder. Disabled by
    # default - a client whose network reaches this backend directly never
    # needs it.
    enable_yandex_relay: bool = False
    yandex_disk_oauth_token: str | None = None
    yandex_disk_watch_path: str = "/1c-export"
    yandex_poll_interval_seconds: int = 300

    # Optional module: live 5Systems (Alpha-Auto) lookup by vehicle plate.
    #
    # The nightly 1C export (see 1c/TestExportOrders.bsl, now a once-daily
    # job rather than every 30 minutes - see DEPLOYMENT.md) only reaches
    # today's newly-created work orders the following morning. This gives
    # the Planner a way to look one up immediately when an operator is
    # scheduling a car whose ЗН was just created in Alpha-Auto: a plate
    # search against 5Systems' own REST API (api.5systems.ru), which is
    # unrelated to the 1C export path entirely - see
    # services/fivesystems_client.py for the full flow and why it only
    # writes a *stub* WorkOrder row (never overwrites one the real import
    # already populated). Disabled by default - this is a Pan Motors/
    # 5Systems-specific integration, not something every client has.
    enable_fivesystems_lookup: bool = False
    fivesystems_api_base_url: str = "https://api.5systems.ru"
    fivesystems_username: str | None = None
    fivesystems_password: str | None = None
    fivesystems_company_uuid: str | None = None

    # Which work order status value(s) count as "revenue" for the dashboard's
    # reporting endpoints (monthly summary, by-department summary) - comma
    # separated, e.g. "Закрыт". A work order in any other status (open, in
    # progress, ...) still exists and is visible on the work orders list, it
    # just isn't counted as earned revenue yet. Left empty by default (no
    # restriction) since the actual status string is client-specific data,
    # not something the core should hardcode - see ARCHITECTURE.md.
    revenue_statuses: str = ""

    # Work-order statuses that mean "this visit is over" for the telephony
    # conversion of EXISTING clients (Аналитика): a repeat client counts only
    # if every earlier work order is in one of these - a client with an order
    # still in progress is most likely calling about that repair, not
    # booking a new one. Comma-separated; client-specific data like
    # revenue_statuses above, hence config rather than code.
    conversion_finished_statuses: str = "Закрыт,Отказ"
    # ... and the one of them that, when reached on the very day of a call,
    # still means "the car is being handed over right now" (the call is about
    # that repair, not a new booking). A refusal on that day does not.
    conversion_closed_status: str = "Закрыт"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def revenue_statuses_list(self) -> list[str]:
        return [status.strip() for status in self.revenue_statuses.split(",") if status.strip()]

    @property
    def conversion_finished_statuses_list(self) -> list[str]:
        return [
            status.strip()
            for status in self.conversion_finished_statuses.split(",")
            if status.strip()
        ]

    @property
    def is_development(self) -> bool:
        return self.environment.lower() in {"development", "dev", "local"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
