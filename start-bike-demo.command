#!/bin/bash
# Freyja - the bike demo on a Mac (or Linux): Freyja with the fictional bike maker Hollin, and Hollin's website.
# Its data is data/bikes.db. Your own data (stock.db) is not touched.
# First time on a Mac: open Terminal, type   bash   and a space, drag this file into the window, press Enter.
cd "$(dirname "$0")" || exit 1

fail() { echo; echo "  It did not start: $1"; echo; exit 1; }

PY=""
for p in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$p"; break; fi
done
[ -n "$PY" ] || fail "Freyja needs Python 3.11 or newer. Install it from https://www.python.org/downloads/ and start this again."

for port in 8010 8090; do
  "$PY" -c "import socket; s = socket.socket(); s.settimeout(1); raise SystemExit(s.connect_ex(('127.0.0.1', $port)) == 0)" \
    || fail "something already uses the address localhost:$port. Close the other demo window first."
done

if [ ! -x .venv/bin/python ]; then
  echo "  Creating the Python environment, once..."
  "$PY" -m venv .venv || fail "the Python environment could not be made."
fi
V="$PWD/.venv/bin/python"
"$V" -m pip install -q --disable-pip-version-check --only-binary=:all: -r requirements.txt httpx || fail "the Python packages could not be installed. Is the internet working?"
# Makes the demo, or gives an older one the new options and pictures. Quotes and orders stay.
"$V" backend/demo_bikes.py --refresh || fail "see the messages above."

# Printed documents become PDFs through Chrome or Edge, when one is there.
for b in "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"; do
  if [ -z "$SM_BROWSER" ] && [ -x "$b" ]; then export SM_BROWSER="$b"; fi
done

"$V" website/site_server.py &
SITE=$!
trap 'kill $SITE 2>/dev/null' EXIT
( sleep 6
  for u in http://localhost:8010 http://localhost:8090; do
    if command -v open >/dev/null 2>&1; then open "$u"; else xdg-open "$u" >/dev/null 2>&1; fi
  done ) &

echo
echo "  Freyja:       http://localhost:8010   (DEMO / demo1234)"
echo "  The website:  http://localhost:8090"
echo "  Keep this window open. Ctrl+C stops both."
echo
cd backend && SM_DB="$PWD/../data/bikes.db" "$V" -m uvicorn main:app --port 8010
