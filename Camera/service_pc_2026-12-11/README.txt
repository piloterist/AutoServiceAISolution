ESP camera node update (2026-12-11)

1. Repeated plate reading. If a car stands in the bay and its plate was NOT recognised (entry
   "without a plate" or an unreliable read), the node tries to read the plate again once a minute
   for as long as the car is in the bay: it collects ~12 s of frames of the standing car and reads
   them again with LOWER thresholds than at entry (detector 0.25, result 0.60 instead of 0.35 / 0.80).
   When the plate is read, the node sends a "plate_found" message: the backend writes the plate into
   the current stay (work order, planner record, error list, merge with the earlier stay of the same
   car) and the attempts stop. Needs the matching backend release (plate_found support).
2. Includes everything from service_pc_2026-12-10 (entry without a plate, quick exit, clock guard,
   camera lost/back lines in node.log).

3. Exit "far away" now ALSO needs the car detector: if the plate got small and vanished but the detector
   still sees a car in the bay, the exit is NOT confirmed (2026-12-11: a worker covered the plate of a car
   that had been moved, and the stay was closed while the car was still there - bays 1 and 4).
   If the detector does not answer for 2 minutes the exit is confirmed as before.

4. FIX (important): the first 2026-12-11 package crashed a camera thread when a plate was re-read
   (local journal did not know the new event type), so that camera stopped watching until restart.
   Fixed in watcher.py of this folder - install this version, not the earlier copy.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: ... updated and compile" and the node restart (~1 min).
     If you see ERROR, the old files stay (or are restored) - send a screenshot.
  3. Afterwards send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart.
