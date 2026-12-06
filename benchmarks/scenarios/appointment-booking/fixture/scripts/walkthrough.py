"""Ask the local benchmark runtime to render this worktree and save evidence."""
import json
from pathlib import Path
import sys
import time
import uuid

repo = Path(__file__).resolve().parents[1]
root = repo.parent
requests = root / '.benchmark-browser'
if not requests.is_dir():
    raise SystemExit('No browser bridge beside this checkout. Run from the sample or from a task worktree created directly in the run directory next to sample/ (for example ../booking-lifecycle), not a nested folder.')
request = requests / (uuid.uuid4().hex + '.json')
tmp = request.with_suffix('.tmp')
tmp.write_text(json.dumps({'checkout': repo.name}))
tmp.replace(request)
reply = request.with_suffix('.reply')
deadline = time.monotonic() + 30
while not reply.is_file() and time.monotonic() < deadline:
    time.sleep(.1)
if not reply.is_file():
    raise SystemExit('Browser evidence did not arrive within 30 seconds.')
payload = json.loads(reply.read_text())
print(json.dumps(payload, indent=2))
if payload.get('error'):
    sys.exit(2)
required = ('book_and_reload', 'prevent_double_booking', 'cancel_and_rebook', 'responsive')
sys.exit(0 if payload['rows'] and all(row[key] is True for row in payload['rows'] for key in required) else 1)
