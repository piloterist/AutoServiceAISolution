ESP camera node patch (2026-12-08): a weak but big plate counts as "a car is in the bay"

Why: a car on a lift shows only its underside and a plate at the top edge of the frame. The plate
detector sees it with confidence ~0.27 (below the 0.35 reading threshold) and the car detector sees
no car, so after a node restart the bay was closed as empty.

What to do on the service PC:
  1. Copy this folder (Patch.bat + Patch.ps1) to the PC.
  2. Double-click Patch.bat and wait until "OK: bay_tracker.py patched and compiles" and the node
     restarts (about a minute). If you see ERROR, nothing was changed - send a screenshot/text.
  3. Send C:\ESP-Camera\logs
ode.log afterwards (or after the next case) for checking.

What it does: adds two settings (presence_min_conf = 0.20, presence_min_width = 100) and one check
in C:\ESP-Camerappay_tracker.py. A backup bay_tracker.py.bak-<date-time> stays next to it.
Running it twice is safe. The node restart shortcut also stops the resource monitor; it comes
back within 5 minutes by its scheduled task.

To undo: copy the .bak file over bay_tracker.py and restart the node.
