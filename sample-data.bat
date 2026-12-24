@echo off
rem  sample-data.bat          add sample enquiries so Reports looks alive
rem  sample-data.bat remove   delete them again (real chats are not touched)
rem  Start the agent with deploy.bat first.
cd /d "%~dp0"
docker compose exec agent python -m scripts.sample_data %1
pause
