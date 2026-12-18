ESP camera node update (2026-12-17, swap): install AFTER the rfdetr package. It replaces one file, bay_tracker.py.

Fixes a serious miss (bay 5, 2026-12-17): the old car left, a different car stopped on the same spot with the
plate at the same size, and the node never noticed - the old car's stay stayed open (the plate "did not move",
so it was not treated as leaving). Now, while a car is parked, big readable plates in the frame are collected in
15-second windows; two windows in a row with a reliable plate that is clearly different (3 or fewer of the
first 6 characters match) are an exit of the old car and an entry of the new one. A dirty plate of the SAME car
read with a mistake in one or two characters does not trigger it.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: bay_tracker.py updated and compiles." and the node restart (~1 min).
  3. If something looks wrong, send C:\ESP-Camera\logs\node.log.

Old file is kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy it back and restart the node.
No backend release is needed.
