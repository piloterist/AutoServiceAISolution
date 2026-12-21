ESP camera node update (2026-12-21, diag): replaces two files, bay_tracker.py and watcher.py. Install AFTER the 2026-12-20 look package.

What changes (all from bay 2, 2026-12-21: an empty box stayed "occupied", the node invented a new plate every 2 minutes):
  1. A plate read with confidence below 25% (first 6 characters; and not found among known work-order plates) is NOT
     written as digits. The stay is recorded "without a plate" (needs check) - no more "S951KS99 14%", "K151KK11",
     "S111KN99"... Reads that match a known work-order plate are unaffected. Setting: min_plate_confidence = 0.25.
  2. Safety net: if the plate is not in the frame and the car detector says "no car" for 10 minutes in a row
     (checks every 4 s, any "car seen" restarts the count), the node writes the exit by itself, time = start of the
     emptiness. Setting: forced_exit_empty_sec = 600 (0 turns it off).
  3. Diagnostics: every 5 minutes, for every occupied box, the node log gets a line
     "camN: бокс занят, трекер ждёт: <state, plate, how long no plate, empty checks, empty run>; номер в кадре видели N с назад".
     If a box is stuck again, send C:\ESP-Camera\logs\node.log - the line shows what blocks the exit.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: bay_tracker.py and watcher.py updated and compile." and the node restart (~1 min).
  3. If something looks wrong, send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart the node.
