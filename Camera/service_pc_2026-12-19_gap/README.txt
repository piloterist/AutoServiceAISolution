ESP camera node update (2026-12-19, gap): install AFTER the 2026-12-17 swap package. It replaces one file, bay_tracker.py.

Fixes a miss (bay 2, 2026-12-19): a car without a plate left, a different car with a clean plate stood in its place, and
the node took the new plate for "the same car whose plate became readable" - the old stay stayed open, the plate was
written into it. Now the node remembers whether the box was seen EMPTY (2 or more "no car in the box" checks in a row)
while a car without a plate stood there. If afterwards a plate is read reliably (80% or better), it is an exit of the
old car and an entry of the new one. If the box was never seen empty, the plate is just added to the stay as before.
The server side (human decisions, unreliable first read) is a separate backend release.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: bay_tracker.py updated and compiles." and the node restart (~1 min).
  3. If something looks wrong, send C:\ESP-Camera\logs\node.log.

Old file is kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy it back and restart the node.
