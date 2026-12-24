@echo off
setlocal
rem  deploy.bat          live: agent + dashboard + public tunnel + Meta webhook
rem  deploy.bat demo     real AI, chatting from the dashboard's simulator (no WhatsApp needed)
rem  deploy.bat offline  rehearsal: simulator + scripted AI, no WhatsApp or AI calls
rem  deploy.bat stop     stop everything
cd /d "%~dp0"
title WhatsApp Agent - Deploy

rem API sending number checked before Meta is changed (currently Meta's test number).
set "WHATSAPP_NUMBER=15556438758"
set "PS=powershell -NoProfile -ExecutionPolicy Bypass"
set "MODE=%~1"
if not defined MODE set "MODE=live"
if /i not "%MODE%"=="live" if /i not "%MODE%"=="demo" if /i not "%MODE%"=="offline" if /i not "%MODE%"=="stop" (
    echo Unknown option "%MODE%". Use: deploy.bat, deploy.bat demo, deploy.bat offline or deploy.bat stop
    exit /b 1
)

cls
echo ==== STOPPING OLD COPY ====
%PS% -File scripts\stop_all.ps1
if errorlevel 1 goto failed
if /i "%MODE%"=="stop" (
    echo Everything is stopped.
    exit /b 0
)

echo.
echo ==== CHECKING SETUP ====
where uv >nul 2>nul
if errorlevel 1 (
    echo uv is not installed. Get it from https://docs.astral.sh/uv/ and try again.
    goto failed
)
if not exist .env (
    echo The .env file is missing.
    goto failed
)
if not exist data mkdir data
uv sync --locked
if errorlevel 1 goto failed

echo.
echo ==== STARTING BACKEND + DASHBOARD ====
set "AGENT_ARGS="
if /i "%MODE%"=="offline" set "AGENT_ARGS=-Offline"
if /i "%MODE%"=="demo" set "AGENT_ARGS=-Simulator"
rem Hidden, so closing a window cannot stop it. Use deploy.bat stop.
%PS% -Command "Start-Process cmd.exe -WindowStyle Hidden -ArgumentList '/c %PS% -File Start-Jewellery-Demo.ps1 %AGENT_ARGS% > data\agent.log 2>&1'"
set /a TRIES=0
:wait_agent
curl -fs -m 3 http://127.0.0.1:8000/healthz >nul 2>nul
if not errorlevel 1 goto agent_ready
set /a TRIES+=1
if %TRIES% geq 60 (
    echo The agent did not start. Its log:
    type data\agent.log
    goto failed
)
ping -n 2 127.0.0.1 >nul
goto wait_agent
:agent_ready
echo Agent is healthy.
if /i not "%MODE%"=="live" goto ready

echo.
echo ==== STARTING PUBLIC TUNNEL ====
if exist data\tunnel-url.txt del data\tunnel-url.txt
%PS% -Command "Start-Process cmd.exe -WindowStyle Hidden -ArgumentList '/c %PS% -File Start-Tunnel.ps1 > data\tunnel-window.log 2>&1'"
set "URL="
set /a TRIES=0
:wait_tunnel
if exist data\tunnel-url.txt set /p URL=<data\tunnel-url.txt
if defined URL goto tunnel_ready
set /a TRIES+=1
if %TRIES% geq 60 (
    echo WARNING: no tunnel address after a minute. See data\tunnel-window.log
    goto meta_failed
)
ping -n 2 127.0.0.1 >nul
goto wait_tunnel
:tunnel_ready
echo Tunnel: %URL%

echo.
echo ==== CONNECTING WHATSAPP (META) ====
set /a TRIES=0
:connect
rem A new tunnel address can take a little while to become reachable.
ping -n 9 127.0.0.1 >nul
uv run python -m scripts.connect_meta --expected-number %WHATSAPP_NUMBER% --apply
if not errorlevel 1 goto ready
set /a TRIES+=1
if %TRIES% lss 5 (
    echo Trying again...
    goto connect
)
:meta_failed
echo.
echo WARNING: WhatsApp is NOT connected, so customer messages will not arrive.
echo   HTTP 401 above: put a new WHATSAPP_ACCESS_TOKEN in .env, then run deploy.bat again.
echo   Cannot reach graph.facebook.com: use another internet connection, such as a hotspot.
echo The dashboard still works. To chat without WhatsApp, run: deploy.bat demo

:ready
echo.
echo ==== RUNNING ====
echo Dashboard: http://127.0.0.1:8000
echo Stop with: deploy.bat stop
if not defined DEPLOY_NO_BROWSER start "" http://127.0.0.1:8000
echo.
echo ==== FOLLOWING LOGS (Ctrl+C or closing this window leaves the agent running) ====
%PS% -Command "Get-Content -LiteralPath 'data\agent.log' -Wait"
exit /b 0

:failed
echo.
echo DEPLOY FAILED. Fix the problem above and run deploy.bat again.
pause
exit /b 1
