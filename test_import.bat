@echo off
cd /d "%~dp0"
echo Test 1: config_manager
python -c "from config_manager import ConfigManager; print('OK')"
echo Test 2: overlay
python -c "from overlay import OverlayManager; print('OK')"
echo Test 3: game_detector
python -c "from game_detector import GameDetector; print('OK')"
echo Test 4: timer_engine
python -c "from timer_engine import TimerEngine; print('OK')"
echo Test 5: tray_app
python -c "from tray_app import TrayApp; print('OK')"
echo.
pause
