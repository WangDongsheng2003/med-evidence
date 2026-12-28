@echo off
call "%~dp0deploy\workbench.cmd" stop
if errorlevel 1 pause
