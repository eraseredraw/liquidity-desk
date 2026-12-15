@echo off
setlocal
set PYTHONIOENCODING=utf-8
python3.13.exe "%~dp0..\..\sentinel.py" %*
endlocal