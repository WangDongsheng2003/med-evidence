@echo off
call "%~dp0deploy\workbench.cmd" start --open
if errorlevel 1 pause
