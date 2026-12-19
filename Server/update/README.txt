ESP server update
=================
What it does: Update-Server.bat downloads the latest code of the repository (branch main; the repository is public, no password
or token), builds new Docker images (backend and site) and restarts the mirror and the shadow on them. The mirror database
refreshes by itself; on the shadow only the migration step is run on its copy of the data (a rehearsal of the cloud release).
The infrastructure files of the repository (docker-compose.yml, refresh.sh, load.sh) are updated too.

Not touched: the real (cloud) site, the camera node (its packages are installed by hand, as before), the databases' contents.

If nothing changed since the last run it says so and does nothing. If the new version does not answer after the restart,
it goes back to the previous images and files by itself and writes ERROR in update_last.txt.

Run: double-click Update-Server.bat (asks for administrator rights). The first time it builds from scratch (10-15 minutes),
later runs are faster (Docker keeps the unchanged layers).
Nightly (optional): Schedule-Update.bat registers the task "ESP Server Update" at 05:00 under your account.

Where to look: C:\ESP\update\update_last.txt (latest result: OK / ERROR), update_last_ok.txt, logs\ (full text).
Going back by hand: in C:\ESP\mirror or C:\ESP\shadow copy .env.prev over .env and docker-compose.prev.yml over docker-compose.yml,
then run docker compose --env-file .env up -d there. The old images stay on the disk (the last two versions).

Safety: the shadow is never switched to a version without the shadow mode (it would run the real background jobs).
