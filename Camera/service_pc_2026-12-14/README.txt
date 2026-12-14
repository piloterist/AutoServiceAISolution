ESP camera node update (2026-12-14): "look" fingerprint of a car that entered WITHOUT a plate

Problem (bay 2, 2026-12-14): a car without a plate left, 2 minutes later ANOTHER car without a plate
came in - the server treated it as the same car (a car without a plate keeps disappearing from the frame
while it is on the lift), cancelled the exit and kept one long stay.

What this does: when the node reports an entry without a plate it now also sends a colour histogram of
the car body (15 numbers, no picture). The server compares it with the previous car of the bay: if the
look is clearly different (white car after a dark one), it is a NEW car - the old stay stays closed and a
new one is opened. Similar looks still continue the same stay, as before. The similarity is written into
the entry's note ("вид машины: сходство с прежней 0.xx") - these numbers will be used to tune the
threshold. Needs the matching backend release (new column bay_events.appearance) - install AFTER the site.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat, wait for "OK: ... updated and compile" and the node restart (~1 min).
  3. Afterwards, if something looks wrong, send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart the node.
