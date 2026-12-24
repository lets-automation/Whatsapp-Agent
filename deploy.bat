@echo off
setlocal
rem  deploy.bat          live: agent + dashboard + public tunnel + WhatsApp connection
rem  deploy.bat demo     real AI, chatting from the dashboard's simulator (no WhatsApp needed)
rem  deploy.bat offline  rehearsal: simulator + scripted AI, no WhatsApp or AI calls
rem  deploy.bat stop     stop everything (chats are kept)
rem  Runs in Docker (Docker Desktop must be installed).
cd /d "%~dp0"
title WhatsApp Agent - Deploy
if not defined AGENT_PORT set "AGENT_PORT=8000"
set "MODE=%~1"
if not defined MODE set "MODE=live"
if /i not "%MODE%"=="live" if /i not "%MODE%"=="demo" if /i not "%MODE%"=="offline" if /i not "%MODE%"=="stop" (
    echo Unknown option "%MODE%". Use: deploy.bat, deploy.bat demo, deploy.bat offline or deploy.bat stop
    exit /b 1
)
set "FILES=-f compose.yaml"
if /i "%MODE%"=="demo" set "FILES=-f compose.yaml -f compose.demo.yaml"
if /i "%MODE%"=="offline" set "FILES=-f compose.yaml -f compose.offline.yaml"

cls
echo ==== CHECKING DOCKER ====
docker info >nul 2>nul
if not errorlevel 1 goto docker_ready
echo Starting Docker Desktop, please wait...
docker desktop start
docker info >nul 2>nul
if not errorlevel 1 goto docker_ready
echo Docker is not running. Open Docker Desktop, wait until it says "running", then try again.
goto failed
:docker_ready
if not exist .env (
    echo The .env file is missing.
    goto failed
)
if /i "%MODE%"=="stop" goto stop

echo.
echo ==== BUILDING ====
docker compose build --quiet agent
if errorlevel 1 goto failed

echo.
echo ==== STOPPING OLD COPY ====
rem A copy started without Docker, if any.
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\stop_all.ps1 -SkipPortCheck
docker compose --profile live rm --stop --force connector agent
if errorlevel 1 goto failed
if /i not "%MODE%"=="live" docker compose --profile live rm --stop --force tunnel
if not exist data\logs mkdir data\logs
if not exist backups mkdir backups
docker compose run --rm --no-deps -v "%CD%\data:/old:ro" agent python -m scripts.import_chats /old
if errorlevel 1 goto failed

echo.
echo ==== STARTING BACKEND + DASHBOARD ====
docker compose %FILES% up -d --wait --wait-timeout 90 agent
if errorlevel 1 (
    echo The agent did not start. Its log:
    docker compose logs --no-log-prefix --tail 30 agent
    goto failed
)
if /i not "%MODE%"=="live" goto ready

echo.
echo ==== CONNECTING WHATSAPP ====
rem The tunnel keeps running between deployments, so its address stays the same.
docker compose run --rm --no-deps agent python -m scripts.keep_connected --check-token
if errorlevel 1 (
    docker compose --profile live up -d tunnel connector
    goto not_connected
)
docker compose --profile live up -d --wait --wait-timeout 150 tunnel connector
if not errorlevel 1 goto ready
:not_connected
echo.
echo WARNING: WhatsApp is NOT connected, so customer messages will not arrive.
docker compose logs --no-log-prefix --tail 6 connector
echo   Token expired: put a new WHATSAPP_ACCESS_TOKEN in .env, then run deploy.bat again.
echo   Cannot reach graph.facebook.com: use another internet connection, such as a hotspot.
echo   It keeps trying by itself. To chat without WhatsApp, run: deploy.bat demo

:ready
echo.
echo ==== RUNNING ====
docker compose --profile live ps --format "table {{.Service}}\t{{.Status}}"
echo Dashboard: http://127.0.0.1:%AGENT_PORT%
echo Stop with: deploy.bat stop
if not defined DEPLOY_NO_BROWSER start "" http://127.0.0.1:%AGENT_PORT%
echo.
echo ==== FOLLOWING LOGS (Ctrl+C or closing this window leaves the agent running) ====
docker compose --profile live logs --no-log-prefix --follow --tail 20 agent connector
exit /b 0

:stop
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\stop_all.ps1 -SkipPortCheck
docker compose --profile live down
if errorlevel 1 goto failed
echo Everything is stopped. Chats are kept.
exit /b 0

:failed
echo.
echo DEPLOY FAILED. Fix the problem above and run deploy.bat again.
if not defined DEPLOY_NO_BROWSER pause
exit /b 1
