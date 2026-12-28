import sys, os, json, time, subprocess, signal
from pathlib import Path
# Live protection check (pause, resume, abort) against a running-style watcher, in its OWN state dir.
# GPUWATCH_PREFIX = the gpu-watch install prefix (the GPU workstation uses ~/ai/gpu-watch; default ~/.local/share/gpuwatch).
# GPUWATCH_LIVETEST_DIR = where this check keeps its overrides and state (default: <prefix>/livetest). Production state is untouched.
base = Path(os.environ.get("GPUWATCH_PREFIX") or Path.home() / ".local/share/gpuwatch")
sys.path.insert(0, str(base / "lib"))
LT = Path(os.environ.get("GPUWATCH_LIVETEST_DIR") or base / "livetest"); LT.mkdir(parents=True, exist_ok=True)
ov = LT / "overrides.json"
os.environ["GPUWATCH_STATE"] = str(LT / "state"); os.environ["GPUWATCH_OVERRIDES"] = str(ov)
os.environ["GPUWATCH_HOUSE"] = str(base / "lib/house-standards.json")
os.environ["GPUWATCH_PROFILES"] = str(base / "profiles")
from gpuwatch import watcher, device
def mk(over):
    ov.write_text(json.dumps({"protect": over}))
    dev = device.load_device(); dev["fan_control"] = {"kind": "none"}; dev["power_control"] = {"kind": "none"}
    return watcher.Watcher(dev, LT / "state")
def st(p):
    return open("/proc/%d/stat" % p).read().rsplit(")", 1)[1].split()[0]
def run(label, over, expect, secs=14):
    w = mk(over)
    child = subprocess.Popen(["sleep", "300"], start_new_session=True)
    w.store.write({"leases": [{"id": "LT", "name": "livetest", "pid": child.pid, "pgid": child.pid, "own_group": True, "lane": "cpu", "vram_mib": 0, "mem_mib": 100, "since": time.time(), "ttl_s": 600}], "waiting": []})
    t0 = time.time(); seen = None; s = None
    while time.time() - t0 < secs:
        s = w.tick(); time.sleep(2)
        try:
            cur = st(child.pid)
        except OSError:
            cur = "gone"
        if child.poll() is not None: cur = "dead"
        if cur == expect: seen = cur; break
    p = s["protect"]
    print(label, "->", seen or cur, "| cpu_temp", s["sensors"]["cpu_temp_c"], "ram_avail", s["mem"]["ram_avail_mib"], "| pause:", p.get("pause_reasons"), "abort:", p.get("abort_reasons"), "| actions:", p.get("actions"), flush=True)
    return w, child
w, c = run("A temp pause (cpu pause level 55)", {"pause": {"cpu_temp_c": 55}}, "T")
w2 = mk({"pause": {"cpu_temp_c": 90}}); w2.store.write(w.store.read())
for _ in range(4):
    s = w2.tick(); time.sleep(2)
    if st(c.pid) == "S": break
print("B resume after the level is back (hysteresis ok) ->", st(c.pid), "| pause_active", s["protect"]["pause_active"], flush=True)
os.killpg(c.pid, signal.SIGKILL); c.wait()
w, c = run("C ram pause (pause line 20000 MiB, above available)", {"pause": {"ram_avail_mib": 20000}}, "T")
w2 = mk({}); w2.store.write(w.store.read())
for _ in range(6):
    s = w2.tick(); time.sleep(2)
    if st(c.pid) == "S": break
print("D ram back above resume line ->", st(c.pid), flush=True)
os.killpg(c.pid, signal.SIGKILL); c.wait()
w, c = run("E temp abort (abort level 55)", {"abort": {"cpu_temp_c": 55, "grace_s": 3}}, "dead")
print("E exit code of the job:", c.returncode, "(-15 = SIGTERM)")
def _tail_lines(path: Path, n: int = 12, max_chars: int = 230) -> str:
    if not path.is_file():
        return ""
    from collections import deque
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        lines = deque(fh, maxlen=n)
    return "".join(ln.rstrip("\n")[:max_chars] + "\n" for ln in lines)


print("decisions:"); print(_tail_lines(LT / "state" / "decisions.jsonl"), end="")
