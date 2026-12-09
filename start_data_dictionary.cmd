@echo off
cd /d "%~dp0"
python -m src.dict_cli seed
python -m src.dict_cli serve --port 8765 --open
pause
