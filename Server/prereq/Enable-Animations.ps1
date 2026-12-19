# Turns Windows "Animation effects" on for the CURRENT session and saves it (no administrator rights needed).
# ASCII only. Browsers read this setting as prefers-reduced-motion: with animations off, web pages (for example the
# ESP gauge needle) jump instead of moving smoothly. In an RDP session it is usually off by default.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class EspAnim {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, IntPtr pvParam, uint fWinIni);
    [DllImport("user32.dll", SetLastError = true, EntryPoint = "SystemParametersInfo")]
    public static extern bool SystemParametersInfoGet(uint uiAction, uint uiParam, out int pvParam, uint fWinIni);
}
"@

$GET = 0x1042   # SPI_GETCLIENTAREAANIMATION
$SET = 0x1043   # SPI_SETCLIENTAREAANIMATION
$before = 0
[void][EspAnim]::SystemParametersInfoGet($GET, 0, [ref]$before, 0)
Write-Host "Animation effects before: $(if ($before) { 'ON' } else { 'OFF' })"

# 3 = SPIF_UPDATEINIFILE (save) + SPIF_SENDCHANGE (tell the running programs)
[void][EspAnim]::SystemParametersInfo($SET, 0, [IntPtr]1, 3)

$after = 0
[void][EspAnim]::SystemParametersInfoGet($GET, 0, [ref]$after, 0)
Write-Host "Animation effects now:    $(if ($after) { 'ON' } else { 'OFF' })" -ForegroundColor $(if ($after) { "Green" } else { "Red" })
Write-Host ""
Write-Host "Reload the page in the browser (Ctrl+F5). If the animation disappears again after you reconnect by RDP,"
Write-Host "on the laptop open mstsc -> Show options -> Experience and tick 'Menu and window animation'."
