#!/usr/bin/env python3
"""Fans 100% while any gpusched job runs, default (fans-during-jobs stock) otherwise. Owner request 2026-12-12 (pt147u).

No scaling, no temperature curve. Polls the gpusched queue + leases every POLL_S seconds:
  any job running/starting or any lease held -> sudo -n fans-during-jobs full --ttl TTL   (renewed every RENEW_S)
  nothing running                           -> sudo -n fans-during-jobs stock
Robustness: level-triggered (re-reads state every poll, so crashed jobs, cancelled jobs and gpusched restarts are handled);
if the watcher API is down it falls back to queue.json/leases.json; if the state cannot be read it keeps the last decision;
if the fan mode readback drifts from the wanted mode (e.g. fans-during-jobs dead-man fired) it re-applies; fans-during-jobs's own root dead-man
returns to stock within TTL if this service dies while fans are full; on SIGTERM/stop it restores stock.
Runs as a systemd --user service (user units may use the passwordless `sudo -n /usr/local/sbin/fans-during-jobs`)."""
import json, os, signal, subprocess, sys, time, urllib.request
from pathlib import Path

HOME = Path.home()
# State dir (log + status). Override with FANS_DURING_JOBS_DIR; default is the XDG state dir.
D = Path(os.environ.get("FANS_DURING_JOBS_DIR") or (Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "retro-fans-during-jobs"))
LOG = D / "fans-during-jobs.log"
STATUS = D / "status.json"
SD = Path(os.environ.get("GPUWATCH_STATE") or HOME / ".local/state/gpuwatch")
API = "http://127.0.0.1:18790"
retro = ["sudo", "-n", "/usr/local/sbin/fans-during-jobs"]
POLL_S, TTL, RENEW_S = 2.0, 120, 45
ACTIVE = {"running", "starting", "granted"}

def hw(name):
    for h in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            if (h / "name").read_text().strip() == name:
                return h
        except OSError:
            pass
    return None
A, C = hw("asus"), hw("asus_custom_fan_curve")

def rd(p):
    try:
        return p.read_text().strip()
    except Exception:
        return "?"

def fans():
    return (f"cpu_rpm={rd(A/'fan1_input')} gpu_rpm={rd(A/'fan2_input')} asus_en={rd(A/'pwm1_enable')},{rd(A/'pwm2_enable')} "
            f"curve_en={rd(C/'pwm1_enable')},{rd(C/'pwm2_enable')} cpuT={int(rd(Path('/sys/class/hwmon/hwmon4/temp1_input')) or 0)//1000}")

def mode_readback():
    # full  = curve off (2,2) and asus pwm*_enable 0,0 (full-speed mode)
    # stock = custom stock curve on (1,1, old fans-during-jobs stock) OR asus pwm*_enable 2,2 (firmware auto, patched fans-during-jobs stock)
    c = (rd(C / "pwm1_enable"), rd(C / "pwm2_enable"))
    a = (rd(A / "pwm1_enable"), rd(A / "pwm2_enable"))
    if a == ("2", "2"):
        return "stock"
    if c == ("1", "1"):
        return "stock"
    if c == ("2", "2") and a == ("0", "0"):
        return "full"
    return "other:curve=" + ",".join(c) + ";asus=" + ",".join(a)

def log(msg):
    line = f"{time.strftime('%F %T')} {msg} | {fans()}"
    with open(LOG, "a") as f:
        f.write(line + "\n")

def get_json(url):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.load(r)

def busy():
    """Return (busy: bool|None, detail). None = unknown."""
    try:
        q = get_json(API + "/queue")
        l = get_json(API + "/leases")
        run = int(q["totals"]["running"])
        nl = len(l.get("leases", []))
        names = [j.get("name") for j in q.get("jobs", []) if j.get("state") in ACTIVE]
        return (run > 0 or nl > 0), f"api running={run} leases={nl} jobs={names}"
    except Exception as e:
        api_err = type(e).__name__
    try:
        q = json.loads((SD / "queue.json").read_text())
        jobs = q.get("jobs", [])
        if isinstance(jobs, dict):
            jobs = list(jobs.values())
        act = [j.get("name") for j in jobs if j.get("state") in ACTIVE]
        try:
            nl = len(json.loads((SD / "leases.json").read_text()).get("leases", []))
        except Exception:
            nl = 0
        units = subprocess.run(["systemctl", "--user", "list-units", "gpujob-*", "--state=running", "--no-legend", "--plain"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        nu = len([u for u in units.splitlines() if u.strip()])
        return (len(act) > 0 or nl > 0 or nu > 0), f"files(api {api_err}) active={act} leases={nl} gpujob_units={nu}"
    except Exception as e:
        return None, f"unknown (api {api_err}, files {type(e).__name__})"

def apply(mode):
    cmd = retro + (["full", "--ttl", str(TTL)] if mode == "full" else ["stock"])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return r.returncode == 0, (r.stdout + r.stderr).strip().replace("\n", "; ")
    except Exception as e:
        return False, str(e)

stop = False
def on_term(*_):
    global stop
    stop = True
signal.signal(signal.SIGTERM, on_term)
signal.signal(signal.SIGINT, on_term)

def main():
    D.mkdir(parents=True, exist_ok=True)
    log("start: fans-during-jobs companion")
    want, applied_at, last_detail, fails = None, 0.0, None, 0
    while not stop:
        b, detail = busy()
        if b is None:
            target = want  # keep last decision
        else:
            target = "full" if b else "stock"
        now = time.time()
        if target is not None:
            drift = mode_readback() != target
            renew = target == "full" and now - applied_at > RENEW_S
            if target != want or drift or renew:
                ok, msg = apply(target)
                why = "change" if target != want else ("drift" if drift else "renew")
                if not renew or not ok or target != want or drift:
                    log(f"{why}: -> {target} ({'ok' if ok else 'FAILED'}) [{detail}] {msg}")
                if ok:
                    applied_at = now
                    want = target
                    fails = 0
                else:
                    fails += 1
        if detail != last_detail and (b is None or target != want or True):
            if detail.split(" jobs=")[0] != (last_detail or "").split(" jobs=")[0]:
                log(f"state: {detail}")
            last_detail = detail
        try:
            STATUS.write_text(json.dumps({"ts": now, "busy": b, "want": want, "readback": mode_readback(), "detail": detail}))
        except OSError:
            pass
        for _ in range(int(POLL_S * 5)):
            if stop:
                break
            time.sleep(0.2)
    ok, msg = apply("stock")
    log(f"stop: restored stock ({'ok' if ok else 'FAILED'}) {msg}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
