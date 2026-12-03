#!/bin/sh
set -e

# Start FastAPI on loopback (nginx proxies /api/dms and stripped gateway paths)
cd /app/backend
python -m uvicorn main:app --host 127.0.0.1 --port 8000 &

# Serve UI + proxy API
exec nginx -g "daemon off;"
