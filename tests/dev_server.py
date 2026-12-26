"""Run the UI against the mock panel with a fake forecast (no hardware, no network).
   MOCK_STATE=/tmp/x.json python3 tests/dev_server.py"""
import os, sys, time, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import main as m
os.environ.setdefault("MOCK_STATE", "/tmp/czii-mock.json")
panel = m.Panel(os.path.join(os.path.dirname(__file__), "mock_cz2"), "/dev/null", "Living,Bedrooms,Office,Guest")
cfg = {"weather": {"latitude": 30.45, "longitude": -91.15, "rules": [
    {"name": "Freeze protection", "zones": [1, 2], "when": {"forecast_low_below": 32}, "then": {"heat_floor": 70}},
    {"name": "Heat wave", "zones": [3], "when": {"forecast_high_above": 98}, "then": {"cool_cap": 74}}]}}
state = os.environ.get("STATE_PATH", "/tmp/czii-state.json")
if os.path.exists(state): os.remove(state)
def fake():
    now = int(time.time()) // 3600 * 3600
    import math
    return [(now + i * 3600, 41 + 11 * math.sin((i - 9) / 24 * 2 * math.pi) - (i / 6)) for i in range(-1, 50)]
ws = m.WeatherService(30.45, -91.15, fetcher=fake); ws.refresh_if_due(force=True)
ctl = m.Controller(panel, cfg, False, state, 5, True, weather=ws)
ctl.notifier = m.Notifier('t', 'u', sender=lambda p: print('PUSH', p['title'], '|', p['message'], flush=True))
ctl.poll_once(); ctl.event("api", "Zone 2 heat set to 71"); ctl.run_automation()
threading.Thread(target=m.poll_loop, args=(ctl, threading.Event()), daemon=True).start()
from waitress import serve
serve(m.create_app(ctl), host="127.0.0.1", port=int(os.environ.get("WEB_PORT", 8091)))
