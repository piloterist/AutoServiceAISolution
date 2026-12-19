ESP local server - prerequisites (2026-12-19)

On the server PC (over RDP):
  1. Copy this folder to the PC, double-click Install.bat (it asks for administrator rights).
     It turns on WSL2, installs Docker Desktop, creates C:\ESP\{storage,mirror,logs,backups}, opens TCP 80 for the
     local network only and stops the PC from sleeping. Nothing that works now (the camera node) is touched.
  2. RESTART the PC when it says so. Sign in, wait for the Docker whale icon in the tray to stop moving
     (accept the Docker agreement if it asks), double-click Install.bat again - it prints the final check.
  3. To make http://esp.local work: double-click Rename.bat, then restart. After that RDP login is  ESP\<user>
     (or .\<user>). This is optional but wanted; the camera node and Docker are not affected.
  4. If some client PC does not open http://esp.local: run Add-EspHostsEntry.ps1 on THAT PC as Administrator.

Files: storage in C:\ESP\storage (Bays, Calls, Leads), the local site in C:\ESP\mirror.
