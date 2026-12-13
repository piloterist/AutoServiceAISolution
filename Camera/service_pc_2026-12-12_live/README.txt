ESP camera node update (2026-12-12): LIVE video on the "Bays" page

What it does
  A red "LIVE" button appears on every bay tile (next to "Get frame"). It opens the live picture
  of the bay camera. While somebody watches, the node starts ffmpeg, takes the camera's SECOND
  stream (/stream2, low resolution, no re-encoding) and sends 1-second pieces to the backend; the
  browser plays them (delay ~5-8 s). Nobody watching - ffmpeg is stopped, nothing is sent.
  Sound: the camera's built-in microphone (G.711) is converted to AAC; the "Включить звук" button
  in the window turns it on (a browser starts video muted). Needs audio enabled in the camera's
  settings for the sub stream (Video & Audio). To disable: live_audio = false in bays.toml.
  Plate detection is NOT affected: it keeps using the main stream /stream1.

Needs the matching backend + site release (new endpoints /api/v1/bays/live/*). Install this on the
PC AFTER the site was updated; otherwise node.log shows a "backend connection error" line every
few seconds (harmless, but noisy).

Camera settings worth checking (camera web page -> Video):
  - Sub stream (stream2) must be H.264. If it is H.265 the node switches to re-encoding by itself
    (works, but loads the CPU a little) - the node.log line says so.
  - I-frame interval of the sub stream ~ 1-2 s (25-50 frames): shorter pieces = smaller delay.
  - Sub stream bitrate 512-1024 kbit/s is plenty for the picture on the page.

What to do on the service PC:
  1. Copy this whole folder to the PC.
  2. Double-click Install.bat. On the first run it downloads ffmpeg (~90 MB, checksum verified)
     into C:\ESP-Camera\tools\ffmpeg - if the record-clips package already put it there, this
     step is skipped. Wait for "OK: ... updated and compile" and the node restart (~1 min).
  3. Open the Bays page, press LIVE on a bay. The first picture appears in 10-20 seconds.
  4. If it does not: send C:\ESP-Camera\logs\node.log (lines with "live" / "живое видео").

Old files are kept in C:\ESP-Camera\app\_backup-<date-time>. To undo, copy them back
(delete live_stream.py) and restart the node.
