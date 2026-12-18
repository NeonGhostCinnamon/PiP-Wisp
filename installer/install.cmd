@echo off
rem Wrapper that the setup program runs. The real work is in install.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
exit /b %errorlevel%
