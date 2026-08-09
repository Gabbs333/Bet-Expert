#!/bin/bash
pkill -9 -f "uvicorn" 2>/dev/null
sleep 1
cd "/Volumes/Extension Native Data System/Bet Expert/le-parieur-de-luxe-agent"
.venv/bin/python -m uvicorn notifier.api_server:app --host 0.0.0.0 --port 8501 > /tmp/backend.log 2>&1 &
echo "Backend PID: $!"
sleep 2
tail -3 /tmp/backend.log
