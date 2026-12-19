ESP database backup (2026-12-19)

What it does: every night at 03:00 the task "ESP DB Backup" makes a dump of the production database
(PostgreSQL on Timeweb), checks it (it must be readable and have the main tables), uploads it to Yandex.Disk
folder Backups/db as autoservice_YYYYMMDD_HHMM.dump and keeps the newest 30 copies. The Yandex.Disk token is
read from the database (the same one the site uses).

Install on the server PC:
  1. Copy this whole folder to the PC (it is about 50 MB: it carries the PostgreSQL 16 client tools).
  2. Double-click Install.bat (it asks for administrator rights). It copies everything to C:\ESP-Backup,
     registers the task and makes the first backup. Wait for "OK: the first backup is on Yandex.Disk".
  3. backup.env holds the database password: keep it only on the PC (the installer locks it to SYSTEM and
     Administrators). Never send it by messengers.

Check: C:\ESP-Backup\last_ok.txt (time of the last success), C:\ESP-Backup\last_error.txt (the last error, if
any), C:\ESP-Backup\logs\backup-YYYYMM.log. A copy by hand: Task Scheduler -> "ESP DB Backup" -> Run.

Restore (into an EMPTY database, e.g. on the new local server):
  1. Download a copy from Yandex.Disk (Backups/db) to the PC.
  2. Create an empty database, then:
     $env:PGPASSWORD = "<password of the postgres user>"
     powershell -ExecutionPolicy Bypass -File C:\ESP-Backup\Restore-Database.ps1 -Dump C:\path\autoservice_20261219_0300.dump -DbHost 127.0.0.1 -DbPort 5432 -DbUser postgres -DbName autoservice
  Do NOT use a plain pg_restore: the Timeweb database writes the option pg_attver that an ordinary PostgreSQL
  refuses; Restore-Database.ps1 removes it (it carries no data).
  Checked on 2026-12-19: a restore into a clean PostgreSQL 16 gave the same row counts as production.

Change the settings: the number of copies - parameter -Keep of Backup-Database.ps1 (the task argument), the time
- the installer's -Time parameter (run Install-Backup.ps1 again).
