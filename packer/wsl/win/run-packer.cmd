@echo off
rem Runs the Windows packer.exe named in OLYMPUS_PACKER with the xorriso shim in this folder on PATH.
set "PATH=%~dp0;%PATH%"
"%OLYMPUS_PACKER%" %*
