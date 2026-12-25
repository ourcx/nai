@echo off
:reconnect
C:\Windows\System32\OpenSSH\ssh.exe -NT -i C:\Users\Administrator\dots-tts-lab\nainiang-tunnel -o BatchMode=yes -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=C:\Users\Administrator\dots-tts-lab\nainiang-known-hosts -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -R 127.0.0.1:19882:127.0.0.1:9882 nainiang-tts-tunnel@1.14.151.75 >>C:\Users\Administrator\dots-tts-lab\nainiang-tunnel.log 2>&1
timeout /t 5 /nobreak >nul
goto reconnect
