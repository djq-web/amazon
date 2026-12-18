@echo off
cd /d "%~dp0"
python partnerboost_gui.py
if errorlevel 1 pause
