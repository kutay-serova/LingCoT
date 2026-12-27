@echo off
:: LingCoT: NLLB offline translation setup (Windows)
:: Run after setup.bat. Downloads NLLB-200 and optimizes it for your CPU.
::
:: What this does:
::   1. Upgrades .venv\ to the NLLB tier (adds ctranslate2, sentencepiece, numpy)
::   2. Downloads the converted NLLB-200-distilled-600M model from Hugging Face
::      (~630 MB) to source\models\nllb\ and checks it
::   3. Benchmarks your CPU and writes annotator_config.json with optimal settings
::
:: Requires: setup.bat must have been run first.

cd /d "%~dp0"

echo =============================================
echo  LingCoT: NLLB offline translation setup
echo =============================================
echo.

:: -- Check that the base setup has been run -----------------------------------
if not exist ".venv\Scripts\python.exe" (
    echo Base setup is not complete.
    echo Please run setup.bat first, then try again.
    echo.
    pause
    exit /b 1
)

:: -- Step 1: upgrade venv to NLLB tier + download model -----------------------
echo Step 1/2: Downloading NLLB packages and model...
echo (This is a large download and may take several minutes.)
echo.
.venv\Scripts\python.exe source\setup.py --nllb
if %errorlevel% neq 0 (
    echo.
    echo NLLB setup failed. The reason is shown above; running this again is safe.
    pause
    exit /b 1
)

echo.

:: -- Step 2: benchmark CPU and write optimized config -------------------------
echo Step 2/2: Benchmarking your CPU for optimal NLLB settings...
echo.
set "RESULT=NLLB setup complete!"
.venv\Scripts\python.exe source\scripts\corpus_optimize.py
if %errorlevel% neq 0 (
    set "RESULT=NLLB is installed, but the speed test failed."
    echo.
    echo The speed test failed; the reason is shown above. LingCoT keeps the
    echo settings it had. Running this again repeats the test.
    echo.
)

echo =============================================
echo  %RESULT%
echo.
echo  Offline translation is now available in
echo  LingCoT and via the corpus scripts.
echo.
echo  To start the in-app translation server:
echo    .venv\Scripts\python.exe source\scripts\corpus_annotate.py --serve --port 5001
echo =============================================
echo.
pause
