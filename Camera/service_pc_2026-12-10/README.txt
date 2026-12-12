ESP camera node update (2026-12-10)

1. A car stands in an "empty" bay and its plate is not read (covered, dirty, too low/small):
   every 15 s the car detector checks the frame; the car is seen for 3 minutes in a row ->
   an entry WITHOUT a plate is sent. The bay becomes "occupied / check the plate" and the usual
   error appears. The operator then types the plate by hand ("Fix plate" merges the stays).
   Dark frames and "no car" answers reset the wait, so an empty bay / lights off give nothing.
2. Exit without delay: if the plate got small (the car drove away) and is not visible for 20 s,
   the exit is sent at once; the car detector no longer holds it (it saw the NEW car).

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: ... updated and compile" and the node restart (~1 min).
     If you see ERROR, the old files stay (or are restored) - send a screenshot.
  3. Afterwards send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart.
3. Clock guard (added 2026-12-10 evening): the node compares the PC clock with the server (Date header);
   if the PC is more than 60 s off, event times are shifted by that difference and a line is written to node.log.
   (The backend also accepts events dated in the future with the receipt time.)

Backend is not changed by this package.
