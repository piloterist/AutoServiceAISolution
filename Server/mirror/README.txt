ESP local mirror (2026-12-19)

What it is: a VIEW-ONLY copy of the site on this server: http://esp.local (or http://192.168.0.102).
The database is refreshed from the real one every 10 minutes (only READING the real database; a failed refresh keeps
the previous copy). Everything that changes data is refused (a banner says so); all background jobs (telephony,
transcription, 1C, planner relays) are OFF, so the mirror cannot double work or spend money. The real site
autoserviceaisolution.ru is not touched at all.

Install (on the server over RDP): copy this whole folder, double-click Install.bat, wait for
"OK: http://localhost/login answers 200". Then open http://esp.local on any PC of the network.

Roll back at any moment: Stop-Mirror.bat (stops it, data stay) or Remove-Mirror.bat (removes it completely).
After a reboot the mirror starts by itself when Docker Desktop starts (the server has auto-logon).

Photos and call recordings are still read from Yandex.Disk by this mirror (needs internet); the local file storage
comes with the next step.

UPDATE 2026-12-19 (files + comparison):
  - storage-sync (a container): copies the files from Yandex.Disk to C:\ESP\storage - bay snapshots, lead photos
    and the call archive - once completely (the first pass can take hours because of the call audio; the mirror
    works meanwhile and falls back to Yandex.Disk for files that are not copied yet), then every 5 minutes only
    what is new. It only READS Yandex.Disk. The mirror site reads files from C:\ESP\storage first.
  - Compare-Mirror.bat: compares the real database (read only) and the files with the mirror: row counts of all
    tables (up to the time of the last refresh) and the files the mirror database refers to. Prints OK or the
    differences.
  - Status-Mirror.bat also shows the file copy progress and how many files are already in C:\ESP\storage.
  Update = run Install.bat again (it loads the new images and restarts only what changed).

Nightly comparison: double-click Schedule-Compare.bat (as administrator). It registers the task 'ESP Mirror Compare'
(every day 04:00, under your account, no password stored) and runs one comparison at once.
Results: C:\ESP\mirror\compare_last.txt (latest: OK / DIFF / ERROR), compare_last_ok.txt (last clean run), logs\ (full text).
