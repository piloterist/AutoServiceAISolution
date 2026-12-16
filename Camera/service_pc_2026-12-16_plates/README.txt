ESP camera node update (2026-12-16, plates): dirty / small / lifted plates

Problem (bay 1, 2026-12-16): a car with a dirty plate (snow on the grille) entered, the plate detector did
not find it on the full frame (the network shrinks the frame to ~600 px, the plate becomes too small), the
bay stayed "free". Also a car raised on a lift has its plate at the very top of the frame.

What this does (bays only, the gate camera is unchanged):
  * the plate is searched in the LOWER part of the frame first (two overlapping halves, plate is 2x bigger
    for the network), then in the UPPER half (car on the lift), then on the whole frame (as before);
  * a second, bigger detector (YOLOv9-s) is used in addition to the old one when the old one finds nothing.
    Its model file (28 MB) is copied into C:\ESP-Camera\app\models by Install.bat (no internet needed).
Checked on saved frames: the dirty plate (0.74), the lifted car's plate at the top of the frame (0.64) are
now found; plates found before are found at the same place. A search that finds nothing costs more CPU
(up to 8 detector runs instead of 1), but only on frames with motion.
No backend release is needed.

What to do on the service PC:
  1. Copy this whole folder to the PC (the "models" folder too).
  2. Double-click Install.bat, wait for "OK: ... updated and compile; model copied." and the node restart.
  3. Afterwards, if something looks wrong or the PC gets slow, send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back and restart the node.
