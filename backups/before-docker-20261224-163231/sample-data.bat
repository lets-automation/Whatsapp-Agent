@echo off
rem  sample-data.bat          add sample enquiries so Reports looks alive
rem  sample-data.bat remove   delete them again (real chats are not touched)
cd /d "%~dp0"
uv run python -m scripts.sample_data %1
pause
