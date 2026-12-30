@echo off
rem Runs DiscTuner from a copy of the source. The first run fetches the bundled runtime and needs Python 3.11+.
cd /d "%~dp0"
if not exist runtime\python\pythonw.exe python packaging\build.py runtime || (pause & exit /b 1)
start "" runtime\python\pythonw.exe disctuner.pyw
