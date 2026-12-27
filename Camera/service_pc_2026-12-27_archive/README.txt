ESP camera node update (2026-12-27): VIDEO ARCHIVE. Install AFTER the mirror package (2026-12-19) and
the clip recording package (it puts ffmpeg into C:\ESP-Camera\tools\ffmpeg).

What it does:
  - records the SECOND stream (/stream2) of every camera without re-encoding and WITHOUT SOUND, in
    10-second segments: <archive>\<camera>\<yyyy-mm-dd>\<hhmmss>.ts, only 08:00-22:00;
  - keeps 10 days and never more than MaxGb (300 by default): the oldest is deleted first;
  - answers the server when someone opens Boxes -> Video in ESP (only the roles Admin and Director);
  - "Save clip" copies a piece of the record into <archive>\clips - that folder is never cleaned.
Nothing is uploaded to the cloud by itself: the server asks only for what is being watched.

Install: copy this folder to the PC, double-click Install.bat. By default the archive goes to
C:\ESP-Camera\archive; for another disk run in PowerShell:
    powershell -ExecutionPolicy Bypass -File Install.ps1 -ArchiveDir D:\ESP-Archive -MaxGb 300
The installer needs MaxGb + 20 GB free on that disk (otherwise it stops and changes nothing), keeps a
backup of the old files (app\_backup-<date-time>), checks that everything compiles and that bays.toml
is valid (otherwise restores the old files) and restarts the node (~1 min).

Check: in the node log (logs\node.log) there must be "archive: recording 08:00-22:00 ..." right after the
restart and, inside the window, "<camera>: archive: recording started". Then in ESP: Boxes -> "Video".
Turn off (files stay): Disable-Archive.bat.  Undo everything: copy the files from
C:\ESP-Camera\app\_backup-<date-time> back into C:\ESP-Camera\app (and delete archive.py), restart the node.
Exclude one camera: add  archive = false  to its [[camera]] block in bays.toml.
