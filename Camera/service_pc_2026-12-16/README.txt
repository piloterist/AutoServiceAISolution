ESP camera node update (2026-12-16): no false exit for a car raised on the lift

Problem (bay 5, 2026-12-16): a car was raised on the lift, its body is cut by the top edge of the frame.
The car detector did not recognise it (score 0.18 < 0.25, area 0.09 < 0.10), and the plate was not being
searched (the node does not search plates in a quiet frame), so after 60 s the node recorded an exit
while the car was still there.

What this does: when the car detector says "no car", the node now looks for the plate in the frame once
more. A readable plate means the car is in the bay - the exit is NOT confirmed. Nothing else changes.
No backend release is needed.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: ... updated and compile" and the node restart (~1 min).
  3. Afterwards, if something looks wrong, send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart the node.
