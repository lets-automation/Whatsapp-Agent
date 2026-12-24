@echo off
rem  Saves a copy of all chats in the backups folder. The agent keeps running.
rem  The file holds customer data: keep it private.
cd /d "%~dp0"
docker compose exec agent sh -c "python -m app.cli backup backups/chats-$(date +%%Y%%m%%d-%%H%%M%%S).sqlite3"
if errorlevel 1 echo Backup failed. Start the agent with deploy.bat first.
pause
