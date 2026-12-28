@echo off
call "%~dp0deploy\workbench.cmd" check
if not errorlevel 1 call "%~dp0deploy\workbench.cmd" status
pause
