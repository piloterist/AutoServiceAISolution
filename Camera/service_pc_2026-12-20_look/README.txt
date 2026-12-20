ESP camera node update (2026-12-20, look): replaces two files, bay_tracker.py and watcher.py. Install AFTER the 2026-12-19 gap package.

Fixes a miss (bay 2, 2026-12-20): a car with a plate left, a different car whose plate is not readable stood in its place,
and the old stay stayed open for the new car.

The rule: an exit is NEVER written because the box looks empty. When the plate has been absent for 10+ seconds, the node
asks the car detector every 2-4 seconds. A swap is written only when ALL of this happens:
  - the box was seen empty (2 "no car" checks in a row), and then
  - a car is seen again (2 checks in a row), and
  - the old plate is not back in the frame, and
  - the look of the car (body colour histogram) is clearly different from the look of the car at its entry
    (similarity below 0.30, same threshold as on the server).
Then the node sends: exit of the old car + entry "without a plate, check needed" of the new one.
A raised car that the detector lost and then found again looks the same -> nothing is written.
If the look of the entry car is unknown (node restarted) -> nothing is written.
Blind spot: a new plateless car of the SAME colour is not noticed (as before).

Also the node log now says WHY it went LEAVING -> PARKED and why a swap was or was not written ("бокс освобождался...").

The server side (do not drop such an entry as a quick return of the old car) is in the backend release; until it is
deployed, an entry less than 90 s after the exit can be dropped by the server.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: bay_tracker.py and watcher.py updated and compile." and the node restart (~1 min).
  3. If something looks wrong, send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart the node.
