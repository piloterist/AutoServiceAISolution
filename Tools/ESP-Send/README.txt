ESP Send - helper for the "Telegram" button in ESP (window "Video of the mechanic").

What it does: you tick videos and press "Telegram". The helper downloads them, puts the files on the
clipboard and opens the Telegram Desktop (or WhatsApp) chat with the client's phone number. In the chat press
Ctrl+V, then Enter.

Install (once per Windows PC, no administrator rights):
  1. Unpack the archive (ESP-Send.zip) to any folder.
  2. Double-click Install-ESP-Send.bat.
  3. First time in the browser: "Open ESP Send?" - allow and tick "always".

Update: unpack the new archive and run Install-ESP-Send.bat again.
Remove: Uninstall-ESP-Send.bat.

Notes:
  - Works only with servers listed in %LOCALAPPDATA%\ESP-Send\hosts.txt.
  - Links are valid for 15 minutes.
  - Log: %LOCALAPPDATA%\ESP-Send\espsend.log
  - If the client has no Telegram on that number, the chat does not open (the files stay on the clipboard).
