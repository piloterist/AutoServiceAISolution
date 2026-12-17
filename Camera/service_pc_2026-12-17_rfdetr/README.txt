ESP camera node update (2026-12-17, rfdetr): install AFTER the 2026-12-16 packages (plates, v2).

New plate detector (RF-DETR Nano, ONNX), fine-tuned on ~365 labeled frames from our own bays, including
cars raised on a lift. On frames it never saw during training it found the plate in 37 of 37 (old scheme
with the deep search: 84%; on raised cars 100% vs 79%). Used for bays first; if it finds nothing, the old
detectors and the deep search work as before. Gates are not changed.

Files: plate_pipeline.py (updated), rfdetr_plate.py (new), models\rfdetr-plates.onnx (108 MB, new).

What to do on the service PC:
  1. Copy this whole folder to the PC (the model file is big).
  2. Double-click Install.bat, wait for "OK: plate_pipeline.py and rfdetr_plate.py updated and compile; model copied."
     and the node restart (~1 min).
  3. Look at node.log: it must have no errors. If the PC becomes slow or something looks wrong,
     send C:\ESP-Camera\logs\node.log.

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo: copy them back, delete
app\rfdetr_plate.py (or app\models\rfdetr-plates.onnx) and restart the node. Without the model file the node
works exactly as before. No backend release is needed.
