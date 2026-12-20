@echo off
rem Native messaging entry point (the manifest "path"). The browser passes the caller origin as the only argument.
powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -File "%~dp0native-host.ps1" "%~1"
