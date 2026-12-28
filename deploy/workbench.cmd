@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.." || exit /b 1
set "PY=local\vector-env\Scripts\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -X utf8 -B -m deploy.workbench %*
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="9009" echo 请安装 Python 3.11 或更高版本，并建立项目虚拟环境。
popd
exit /b %RESULT%
