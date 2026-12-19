ESP camera node update (2026-12-19, mirror): install AFTER the "swap" package AND after the local mirror
(Server\mirror) is installed and updated to this version.

DOUBLE WRITE (everything that can be written to two places goes to both, not through replication):
  - the frame of every entry/exit event is also written to C:\ESP\storage\Bays\<bay>\<event>.jpg right after the
    event was delivered to the cloud (the same path as on Yandex.Disk);
  - the fresh frame of a bay (once a minute) also goes to the local mirror, so its "Bays" page is live;
  - live video: the node also asks the local mirror who is watching there and sends the stream to it too.
Any problem with the mirror only goes to the log - the sending to the cloud is never affected.

Install: copy this folder to the PC, double-click Install.bat, wait for "OK: node files updated ... double
write is ON." and the node restart (~1 min). The mirror token is read from C:\ESP\mirror\.env by the installer.
Undo the double write only: Disable-DualWrite.bat. Undo everything: copy the files back from
C:\ESP-Camera\app\_backup-<date-time> (and delete mirror_sink.py), restart the node.
