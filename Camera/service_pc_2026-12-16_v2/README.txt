ESP camera node update (2026-12-16, v2): install AFTER the "plates" package; it replaces two files.

1. plate_pipeline.py - the plate search is now cheap by default: the usual one pass over the whole frame
   (as before); the deep search (lower halves, then top windows, both detectors) runs only when that finds
   nothing, not more often than once per 15 s, and remembers where the plate was found (the next frames cost
   one detector run). Weak "plates" (a 31x21 px box on a mechanic's cap) are dropped. This fixes the CPU
   cost of the first plates package (up to 16 runs per frame).
2. vehicle_presence.py - when the whole frame shows no car, three nearly square crops of the upper frame
   are checked (a car raised on a lift is cut by the top edge and was missed: bay 5, 2026-12-16).

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: plate_pipeline.py and vehicle_presence.py updated and compile."
     and the node restart (~1 min).
  3. If something looks wrong or the PC is slow, send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart the node.
No backend release is needed.
