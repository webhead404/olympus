@echo off
rem Stands in for xorriso on Windows: runs the one inside WSL.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0xorriso.ps1" %*
