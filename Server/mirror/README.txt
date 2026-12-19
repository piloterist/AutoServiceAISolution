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
