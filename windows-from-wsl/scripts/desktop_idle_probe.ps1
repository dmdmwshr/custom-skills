# desktop_idle_probe.ps1 - read-only probe, ASCII only (safe for Windows PowerShell 5.1 and PowerShell 7).
# Prints: session=<Windows session id of this process> idle_seconds=<seconds since last keyboard/mouse input>
# Run it through WSL interop (not ssh), after copying it to a Windows path:
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:/Users/12070/AppData/Local/Temp/desktop_idle_probe.ps1'
# session=1 is the user's interactive desktop session; session=0 (what ssh lands in) cannot touch the desktop.
# A small idle_seconds value means the user is working on the machine: do not take the mouse/keyboard/focus.
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class IdleProbe {
  [StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO p);
  public static uint IdleMs() { LASTINPUTINFO i = new LASTINPUTINFO(); i.cbSize = (uint)Marshal.SizeOf(i); GetLastInputInfo(ref i); return (uint)Environment.TickCount - i.dwTime; }
}
"@
$sid = (Get-Process -Id $PID).SessionId
Write-Output ("session=" + $sid + " idle_seconds=" + [math]::Round([IdleProbe]::IdleMs()/1000))
