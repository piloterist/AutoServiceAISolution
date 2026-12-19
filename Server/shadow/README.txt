ESP shadow backend (rehearsal of the move to the local server)
==============================================================
What it is: the REAL backend and site running on this server, next to the mirror, with their OWN writable database. The database
is a copy of the cloud one (loaded by the installer). You can log in with your usual login and work: open work orders, edit
the planner, enter cash entries - to see how the system behaves on this server. Everything written there is lost when the
copy is reloaded. It is a rehearsal, not a second production.

What it does NOT do (on purpose): no background jobs (1C import, Zeon calls, transcription, planner relays), and every outgoing
request is blocked except READING files from Yandex.Disk. So it never writes to Yandex.Disk and never calls Zeon, SpeechKit,
YandexGPT or 5Systems; a button that needs them shows an ordinary error. The cloud site and the mirror are not touched
(the cloud database is only READ).

Address (local network only): site http://esp.local:8180 (or http://192.168.0.102:8180), backend http://192.168.0.102:8100.
A red strip "ТЕНЕВАЯ КОПИЯ" is shown on every page so nobody confuses it with the real site.

Install (once): copy this whole folder to the server, double-click Install.bat (asks for administrator rights). It loads the images
(images-*.tar.gz), loads a copy of the cloud database (about a minute), runs the migration step and starts everything.
Reload a fresh copy of the cloud data at any time: Reset-Shadow.bat.
Stop (data stay): Stop-Shadow.bat. Start: Start-Shadow.bat. Check: Status-Shadow.bat. Full removal: Remove-Shadow.bat.

Files: the shadow reads photos and snapshots from C:\ESP\storage (the mirror's copy) and from Yandex.Disk (reading only).
New files cannot be saved there (writing to Yandex.Disk is blocked): that is expected.
