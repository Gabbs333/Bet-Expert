#!/bin/bash
# Kill existing processes
pkill -f "uvicorn notifier.api_server" 2>/dev/null
pkill -f "vite" 2>/dev/null
sleep 1

# Start backend
cd "/Volumes/Extension Native Data System/Bet Expert/le-parieur-de-luxe-agent"
.venv/bin/python -m uvicorn notifier.api_server:app --host 0.0.0.0 --port 8501 > /tmp/backend.log 2>&1 &
echo "Backend PID: $!"

# Start frontend
cd "/Volumes/Extension Native Data System/Bet Expert/le-parieur-de-luxe-ui"
npm run dev -- --host 0.0.0.0 --port 5173 > /tmp/frontend.log 2>&1 &
echo "Frontend PID: $!"

sleep 3
echo "--- Backend log ---"
tail -5 /tmp/backend.log
echo "--- Frontend log ---"
tail -5 /tmp/frontend.log
