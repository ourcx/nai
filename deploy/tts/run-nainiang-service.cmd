@echo off
set /p TTS_API_TOKEN=<C:\Users\Administrator\dots-tts-lab\nainiang-token.txt
set TTS_HOST=0.0.0.0
set TTS_PORT=9882
C:\Users\Administrator\dots-tts-lab\qwen-env\Scripts\python.exe C:\Users\Administrator\dots-tts-lab\nainiang_service.py >>C:\Users\Administrator\dots-tts-lab\nainiang-service.log 2>&1
