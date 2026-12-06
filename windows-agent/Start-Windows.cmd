@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if errorlevel 1 goto failed
echo AI-kontroll - start for Windows-agent v2.6
echo Programfolder: "%~dp0"
if not exist "agent.py" goto wrongversion
if not exist "quality.py" goto wrongversion
if exist ".venv\Scripts\python.exe" goto deps
where py >nul 2>&1
if errorlevel 1 goto python
py -3 -m venv .venv
if errorlevel 1 goto failed
goto deps
:python
python -m venv .venv
if errorlevel 1 goto missing
:deps
echo Kontrollerar Python och agentfiler...
".venv\Scripts\python.exe" -c "import sys; print('Python:', sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 goto missing
".venv\Scripts\python.exe" -c "import lmstudio, psutil, requests, jsonschema" >nul 2>&1
if not errorlevel 1 goto run
echo Installerar LM Studio SDK...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
:run
".venv\Scripts\python.exe" -c "import agent,sys; print('Agentversion:', agent.AGENT_VERSION); print('Programfil:', agent.__file__); sys.exit(0 if agent.AGENT_VERSION == 2.6 else 1)"
if errorlevel 1 goto wrongversion
echo Startar agenten. Eventuella fel visas nedan.
".venv\Scripts\python.exe" -u agent.py %*
if errorlevel 1 goto failed
goto done
:missing
echo Python 3.10 eller senare behovs. Installera Python och starta igen.
goto done
:wrongversion
echo Agentfilerna kunde inte lasas eller har fel version. Se feltexten ovan.
echo Detta startskript kraver agent.py v2.6 samt quality.py och reporting.py i samma mapp.
echo Hamta windows-agent-v2.6-startfix.zip vid saknade eller gamla programfiler.
goto done
:failed
echo Starten misslyckades. Kopiera felmeddelandet ovan till chatten.
:done
pause

