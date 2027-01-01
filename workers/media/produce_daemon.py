#!/usr/bin/env python3
"""미디어 제작 작업 서버 (ai-engineering SRS 기기 API v1 규칙을 따른다).

  python3 produce_daemon.py serve [--host 127.0.0.1] [--port 8765]
  python3 produce_daemon.py pair --name my-phone --kind android --verified   # 일회용 등록 코드 발급(10분)
  python3 produce_daemon.py pair --name desk-device --kind esp32              # 본인 확인 없는 기기
  python3 produce_daemon.py devices | revoke <device_id>

기기 API v1 (모든 응답에 updated_at, 인증은 Authorization: Bearer <기기 토큰>)
  POST /v1/devices/register            {"code","name"}  -> {"device_id","token"}   (토큰은 이때 한 번만 보인다)
  GET  /v1/summary                     프로젝트 수, 세 목록 총 개수, 승인 대기 상위 3건 (작은 화면용)
  GET  /v1/projects                    ① 현재 프로젝트 목록 (이름, 상태, 목록별 개수)
  GET  /v1/projects/<id>/tasks         ② 프로젝트에서 발생한 작업과 현재 상태 (?list=in_progress|todo|pending_approval)
  GET  /v1/approvals                   ③ 승인이 필요한 것: 무엇을 승인하는지, 대상 버전, 비용 추정, 이 기기의 승인 가능 여부
  GET  /v1/tasks/<id>                  작업 상세 (version, 허용 명령)
  POST /v1/tasks/<id>/command          {"command_id","cmd","expires_at","target","value"}
       cmd: priority | hold | resume | stop   (모든 기기)
            start | approve                    (본인 확인된 기기만, target=작업 version 일치 필요)
  GET  /                               휴대폰 브라우저용 웹 화면

작업(task) = 에피소드(M02-1 등), 프로젝트 = 에피소드가 들어 있는 폴더 묶음(~/.media-worker/projects.json, 없으면 영상 폴더 하나, 이름은 media.json). 목록: 진행 중(작업 실행/대기) · 승인 대기(프레임 완료, 클립 미완 = 크레딧 사용 승인 필요) · 할 일(그 외 미완료).
증거: ~/.media-worker/evidence.jsonl (추가 전용, 이전 레코드 해시 연결). 모든 명령에 owner ID와 device ID 기록.
"""
import os, re, sys, json, time, glob, hashlib, secrets, signal, threading, subprocess, argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import paths

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEOS = paths.videos_dir()
SCENARIOS = paths.scenario_dir(VIDEOS)
HOME = os.environ.get("PRODUCE_HOME", os.path.expanduser("~/.media-worker"))
PRODUCE_CMD = os.environ.get("PRODUCE_CMD")          # 시험용: 이 명령으로 produce.py 대신 실행
FILES = {k: os.path.join(HOME, v) for k, v in {
    "devices": "devices.json", "codes": "pairing-codes.json", "items": "items-state.json",
    "commands": "commands.json", "evidence": "evidence.jsonl", "jobs": "produce-jobs.json", "projects": "projects.json"}.items()}
LOG_DIR = os.path.join(HOME, "jobs")
OWNER_ID = os.environ.get("PRODUCE_OWNER_ID", "local-owner")   # SRS: 나중에 GitHub 사용자 ID로 교체
EP_RE = re.compile(r"^[A-Z]\d{2}-\d{1,2}$")
CREDITS_PER_CLIP = 12
CMD_TTL_MAX = 600
LOCK = threading.RLock()
QUEUE, JOBS = [], []
CURRENT = {"job": None, "proc": None}
FAILS = {}                                   # 등록 코드 시도 제한


def now():
    return int(time.time())


def jload(key, default):
    try:
        return json.load(open(FILES[key], encoding="utf-8"))
    except Exception:
        return default


def jsave(key, obj):
    os.makedirs(HOME, exist_ok=True)
    tmp = FILES[key] + ".tmp"
    json.dump(obj, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, FILES[key])


# ---------------- 증거 기록 (추가 전용, 해시 체인) ----------------
def evidence(event):
    with LOCK:
        os.makedirs(HOME, exist_ok=True)
        prev = "0" * 64
        if os.path.exists(FILES["evidence"]):
            lines = open(FILES["evidence"], encoding="utf-8").read().splitlines()
            if lines:
                prev = json.loads(lines[-1])["hash"]
        rec = {"ts": now(), "owner_id": OWNER_ID, **event, "prev": prev}
        rec["hash"] = hashlib.sha256(json.dumps(rec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with open(FILES["evidence"], "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ---------------- 기기 / 등록 ----------------
def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def cmd_pair(a):
    codes = jload("codes", {})
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    codes[sha(code)] = {"name": a.name, "kind": a.kind, "verified": bool(a.verified and a.kind != "esp32"), "expires": now() + 600}
    jsave("codes", codes)
    print(f"일회용 등록 코드: {code}  (10분 안에 기기에서 /v1/devices/register 로 사용)")
    print(f"이름 {a.name} · 종류 {a.kind} · 본인 확인 {'예(시작/승인 가능)' if codes[sha(code)]['verified'] else '아니오(우선순위·보류·중지·재개만)'}")


def cmd_devices(a):
    for did, d in jload("devices", {}).items():
        print(did, d["name"], d["kind"], "verified" if d["verified"] else "-", "REVOKED" if d.get("revoked") else "active")


def cmd_revoke(a):
    d = jload("devices", {})
    if a.device_id not in d:
        sys.exit("없는 기기입니다")
    d[a.device_id]["revoked"] = True; jsave("devices", d)
    evidence({"actor": "owner", "event": "device_revoked", "device_id": a.device_id})
    print("폐기했습니다. 이 기기의 토큰은 더 이상 쓸 수 없습니다.")


def register(body, ip):
    if FAILS.get(ip, (0, 0))[0] >= 5 and now() - FAILS[ip][1] < 600:
        return 429, {"error": "too_many_attempts"}
    codes = jload("codes", {})
    c = codes.get(sha(str(body.get("code", "")).strip().upper()))
    if not c or c["expires"] < now():
        n = FAILS.get(ip, (0, 0))[0] + 1; FAILS[ip] = (n, now())
        return 400, {"error": "invalid_or_expired_code"}
    del codes[sha(str(body["code"]).strip().upper())]; jsave("codes", codes)
    token = secrets.token_urlsafe(32); did = "dev-" + secrets.token_hex(4)
    devs = jload("devices", {})
    devs[did] = {"name": str(body.get("name") or c["name"])[:40], "kind": c["kind"], "verified": c["verified"],
                 "token_hash": sha(token), "created": now()}
    jsave("devices", devs)
    evidence({"actor": "owner", "event": "device_registered", "device_id": did, "kind": c["kind"], "verified": c["verified"]})
    return 201, {"device_id": did, "token": token, "kind": c["kind"], "verified": c["verified"]}


def auth(handler):
    a = handler.headers.get("Authorization", "")
    if not a.startswith("Bearer "):
        return None, None
    h = sha(a[7:].strip())
    for did, d in jload("devices", {}).items():
        if secrets.compare_digest(d["token_hash"], h) and not d.get("revoked"):
            return did, d
    return None, None


# ---------------- 항목(에피소드) 상태 ----------------
def projects():
    """프로젝트 목록. ~/.media-worker/projects.json 이 있으면 그것, 없으면 기본 프로젝트 하나 (SRS: projects.yaml 의 간이판)."""
    c = jload("projects", None)
    if c:
        return c
    s = paths.settings()
    return [{"id": s["id"], "name": s["name"], "status": "active", "priority": 0, "dir": VIDEOS}]


def project_of(ep):
    for p in projects():
        if os.path.isdir(f"{p['dir']}/{ep}"):
            return p
    return None


def ddir(ep):
    return f"{project_of(ep)['dir']}/{ep}"


def episodes(pid=None):
    out = []
    for p in projects():
        if pid and p["id"] != pid:
            continue
        for x in glob.glob(p["dir"].rstrip("/") + "/[A-Z]??-*"):
            if EP_RE.match(os.path.basename(x)) and (os.path.exists(x + "/keyframes.md") or os.path.exists(x + "/episode.json")):
                out.append(os.path.basename(x))
    return sorted(out)


def n_cuts(ep):
    try:
        return len(json.load(open(f"{ddir(ep)}/episode.json", encoding="utf-8"))["timeline"])
    except Exception:
        return 15


def title_of(ep):
    for p in glob.glob(f"{paths.scenario_dir(project_of(ep)['dir'])}/{ep}-*.md"):
        try:
            return open(p, encoding="utf-8").readline().lstrip("# ").strip()[:60]
        except Exception:
            pass
    return ep


def scan(ep):
    d, n = ddir(ep), n_cuts(ep)
    fr = [i for i in range(1, n + 1) if os.path.exists(f"{d}/frames/cut{i:02d}.png")]
    cl = [i for i in range(1, n + 1) if os.path.exists(f"{d}/clips/cut{i:02d}.mp4")]
    try:
        with open(f"{d}/episode.json", encoding="utf-8") as fh:
            langs = list(json.load(fh)["languages"])
    except (OSError, ValueError, KeyError, TypeError):
        langs = paths.settings()["languages"]
    outs = [f"{d}/{ep}-{lang}.mp4" for lang in langs]
    rendered = all(os.path.exists(o) for o in outs) and bool(cl) and min(os.path.getmtime(o) for o in outs) >= max(
        os.path.getmtime(f"{d}/clips/cut{i:02d}.mp4") for i in cl)
    return n, fr, cl, rendered


def item(ep):
    n, fr, cl, rendered = scan(ep)
    st = jload("items", {}).get(ep, {})
    running = any(j["episode"] == ep and j["state"] in ("queued", "running") for j in JOBS)
    gate = blocked = None
    if rendered and len(cl) == n:
        lst, nxt = "done", None
    elif running:
        lst, nxt = "in_progress", None
    elif len(fr) == n and len(cl) < n:
        lst, nxt, gate = "pending_approval", "flow", "frame_review"
    else:
        nxt = "render" if len(cl) == n else "frames"
        need = {"render": "episode.json", "frames": "keyframes.md"}[nxt]
        if os.path.exists(f"{ddir(ep)}/{need}"):
            lst, gate = "pending_approval", "start"          # 시작 지시를 기다림 (사람의 결정)
        else:
            lst, blocked = "todo", f"{need} 없음"            # 아직 시작할 수 없음
    if st.get("hold") and lst in ("todo", "pending_approval"):
        lst = "hold"
    last = next((j for j in reversed(JOBS) if j["episode"] == ep and j["state"] in ("done", "failed")), None)
    ver = sha(f"{ep}|{nxt}|{fr}|{cl}|{rendered}")[:16]
    return {"id": ep, "project_id": project_of(ep)["id"], "title": title_of(ep), "short": f"{ep} {({'frames': 'frames', 'flow': 'clips', 'render': 'render', None: ''}[nxt])}".strip(),
            "list": lst, "next": nxt, "gate": gate, "blocked_reason": blocked, "priority": st.get("priority", 0), "held": bool(st.get("hold")),
            "progress": {"frames": f"{len(fr)}/{n}", "clips": f"{len(cl)}/{n}", "rendered": rendered},
            "cost_estimate_credits": (n - len(cl)) * CREDITS_PER_CLIP if nxt in ("flow", "frames") and len(fr) == n else 0,
            "version": ver, "last_result": last and {"state": last["state"], "result": last.get("result"), "at": last.get("finished")},
            "updated_at": now()}


def allowed(it, dev):
    out = {"priority"}
    if it["list"] in ("todo", "pending_approval"):
        out.add("hold")
    if it["list"] == "hold":
        out.add("resume")
    if it["list"] == "in_progress":
        out.add("stop")
    if dev["verified"]:
        if it["gate"] == "start":
            out.add("start")
        if it["gate"] == "frame_review":
            out.add("approve")
    return sorted(out)


def visible(it):
    return it["list"] in ("in_progress", "todo", "pending_approval")


def project_view(p):
    its = [i for i in map(item, episodes(p["id"])) if visible(i)]
    counts = {k: sum(1 for i in its if i["list"] == k) for k in ("in_progress", "todo", "pending_approval")}
    return {"id": p["id"], "name": p["name"], "status": p.get("status", "active"), "priority": p.get("priority", 0), "counts": counts}


def approval_view(it, dev):
    """승인이 필요한 것: 무엇을 결정하는지, 어떤 명령으로 결정하는지, 묶이는 버전, 비용, 이 기기의 결정 가능 여부."""
    fr_done, n = (int(x) for x in it["progress"]["frames"].split("/"))
    if it["gate"] == "frame_review":
        cmd = "approve"
        miss = n - int(it["progress"]["clips"].split("/")[0])
        text = f"프레임 {it['progress']['frames']} 준비됨. 승인하면 클립 {miss}개를 생성합니다 (크레딧 약 {it['cost_estimate_credits']})"
    elif it["next"] == "render":
        cmd, text = "start", "클립이 모두 준비됨. 시작하면 음성·자막·효과음을 넣어 렌더링합니다 (크레딧 없음)"
    else:
        cmd, text = "start", f"키프레임 문서로 프레임 {n - fr_done}개를 생성합니다 (크레딧 없음)"
    return {"task": it["id"], "project_id": it["project_id"], "short": it["short"], "gate": it["gate"], "command": cmd,
            "summary": text, "target": it["version"], "cost_estimate_credits": it["cost_estimate_credits"] if cmd == "approve" else 0,
            "progress": it["progress"], "can_approve": cmd in allowed(it, dev), "updated_at": it["updated_at"]}


def approvals(dev):
    its = [i for i in map(item, episodes()) if i["list"] == "pending_approval"]
    its.sort(key=lambda i: (-i["priority"], i["id"]))
    return [approval_view(i, dev) for i in its]


def summary(dev):
    ps = [project_view(p) for p in projects() if p.get("status", "active") != "closed"]
    tot = {k: sum(p["counts"][k] for p in ps) for k in ("in_progress", "todo", "pending_approval")}
    return {"api": 1, "updated_at": now(), "projects": len(ps), "counts": tot,
            "approvals": [{"task": a["task"], "short": a["short"], "can_approve": a["can_approve"]} for a in approvals(dev)[:3]]}


# ---------------- 명령 ----------------
def command(ep, body, did, dev):
    """(http코드, 본문). 접수/거부 모두 증거에 기록."""
    def rec(code, res, extra=None):
        evidence({"actor": "device", "event": "command", "device_id": did, "task": ep, "cmd": body.get("cmd"),
                  "command_id": body.get("command_id"), "target": body.get("target"), "http": code, "result": res, **(extra or {})})
        return code, {"result": res, **(extra or {})}

    cid, cmd = str(body.get("command_id", "")), body.get("cmd")
    if not re.match(r"^[A-Za-z0-9_-]{8,64}$", cid):
        return 400, {"error": "command_id 필요 (8~64자 영숫자)"}
    if cmd not in ("priority", "hold", "resume", "stop", "start", "approve"):
        return 400, {"error": "unknown_command"}
    with LOCK:
        done = jload("commands", {})
        if cid in done:
            return 409, {"error": "already_processed", "previous": done[cid]}
        exp = body.get("expires_at")
        if not isinstance(exp, int) or exp < now() or exp > now() + CMD_TTL_MAX:
            return rec(400, "rejected:expired_or_bad_expiry")
        if ep not in episodes():
            return 404, {"error": "no_such_task"}
        it = item(ep)
        if cmd not in allowed(it, dev):
            why = "device_not_verified" if cmd in ("start", "approve") and not dev["verified"] else "not_allowed_in_state"
            return rec(403 if why == "device_not_verified" else 409, f"rejected:{why}", {"state": it["list"]})
        if cmd in ("start", "approve") and body.get("target") != it["version"]:
            return rec(409, "rejected:stale_target", {"current_version": it["version"]})
        st = jload("items", {}); s = st.setdefault(ep, {})
        extra = {}
        if cmd == "priority":
            if not isinstance(body.get("value"), int) or not -100 <= body["value"] <= 100:
                return rec(400, "rejected:bad_value")
            s["priority"] = body["value"]
        elif cmd == "hold":
            s["hold"] = True
        elif cmd == "resume":
            s["hold"] = False
        elif cmd == "stop":
            stop_job(ep)
        else:                                            # start / approve -> 작업 대기열
            frm, to = ("frames", "frames") if cmd == "start" and it["next"] == "frames" else \
                      ("render", "render") if cmd == "start" else ("flow", "render")
            job = {"id": time.strftime("%m%d-%H%M%S") + "-" + secrets.token_hex(2), "episode": ep, "state": "queued",
                   "from": frm, "to": to, "device_id": did, "command_id": cid, "created": now()}
            JOBS.append(job); QUEUE.append(job); del JOBS[:-30]
            extra = {"job": job["id"], "stages": f"{frm}->{to}"}
        jsave("items", st)
        done[cid] = {"cmd": cmd, "task": ep, "at": now()}
        jsave("commands", dict(list(done.items())[-500:]))
        return rec(202 if cmd in ("start", "approve") else 200, "accepted", extra)


# ---------------- 작업 실행 ----------------
def stop_job(ep):
    j, p = CURRENT["job"], CURRENT["proc"]
    for q in list(QUEUE):
        if q["episode"] == ep:
            QUEUE.remove(q); q.update(state="failed", result="stopped", finished=now())
    if j and j["episode"] == ep and p and p.poll() is None:
        j["stopped"] = True
        p.send_signal(signal.SIGTERM)


def notify(title, msg):
    try:
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}"'], timeout=10)
    except Exception:
        pass


def worker():
    texts = {0: "완료", 1: "실패(3회 시도 후 종료)", 2: "한도/크레딧 소진으로 종료"}
    while True:
        with LOCK:
            job = QUEUE.pop(0) if QUEUE else None
        if not job:
            time.sleep(1); continue
        os.makedirs(LOG_DIR, exist_ok=True)
        logp = os.path.join(LOG_DIR, f"{job['id']}.log")
        base = PRODUCE_CMD.split() if PRODUCE_CMD else [sys.executable, "-u", os.path.join(HERE, "produce.py")]
        cmd = base + [job["episode"], "--from", job["from"], "--to", job["to"], "--yes-flow"]
        job.update(state="running", started=now()); CURRENT["job"] = job
        evidence({"actor": "server", "event": "job_started", "task": job["episode"], "job": job["id"], "device_id": job["device_id"], "stages": f"{job['from']}->{job['to']}"})
        with open(logp, "w") as lf:
            p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT); CURRENT["proc"] = p
            rc = p.wait()
        CURRENT["proc"] = None; CURRENT["job"] = None
        res = "stopped" if job.get("stopped") else texts.get(rc, f"종료코드 {rc}")
        job.update(state="done" if rc == 0 else "failed", code=rc, result=res, finished=now())
        evidence({"actor": "server", "event": "job_finished", "task": job["episode"], "job": job["id"], "code": rc, "result": res})
        notify(f"{job['episode']} 제작", res)


# ---------------- HTTP ----------------
PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>제작 현황</title><style>body{font:16px system-ui;margin:12px;max-width:560px}button{font-size:16px;padding:8px 12px;margin:2px}
.c{border:1px solid #ccc;border-radius:8px;padding:10px;margin:8px 0}.a{border-color:#d90}small{color:#666}h4{margin:16px 0 4px}</style>
<h3>제작 현황</h3><div id=reg><input id=code placeholder="등록 코드"> <button onclick=reg()>등록</button></div><div id=app></div>
<script>
const T=()=>localStorage.getItem('tok'),H=()=>({Authorization:'Bearer '+T()});
const api=async(p,o)=>{const r=await fetch(p,{...o,headers:{...H(),'Content-Type':'application/json'}});return[r.status,await r.json()]};
async function reg(){const r=await fetch('/v1/devices/register',{method:'POST',body:JSON.stringify({code:code.value,name:'browser'})});const j=await r.json();if(j.token){localStorage.setItem('tok',j.token);load()}else alert(j.error)}
async function cmd(id,c,t){if(c=='approve'&&!confirm(id+' 승인할까요? (크레딧 사용)'))return;if(c=='start'&&!confirm(id+' 시작할까요?'))return;
 const[s,j]=await api('/v1/tasks/'+id+'/command',{method:'POST',body:JSON.stringify({command_id:'w'+Date.now()+Math.random().toString(36).slice(2,8),cmd:c,target:t,expires_at:Math.floor(Date.now()/1000)+120})});
 if(s>=400)alert(JSON.stringify(j));load()}
const esc=t=>String(t).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function load(){if(!T())return;const[s,sm]=await api('/v1/summary');if(s!=200){app.textContent='인증 필요';return}
 document.getElementById('reg').style.display='none';let h='<h4>승인 필요 ('+sm.counts.pending_approval+')</h4>';
 const[,ap]=await api('/v1/approvals');for(const a of ap.approvals)h+='<div class="c a"><b>'+esc(a.task)+'</b><br>'+esc(a.summary)+'<br>'+(a.can_approve?'<button onclick="cmd(\''+esc(a.task)+'\',\'+esc(a.command)+'\',\''+esc(a.target)+'\')">'+(a.command=='start'?'시작 승인':'승인')+'</button>':'<small>이 기기는 승인 권한 없음</small>')+'</div>';
 if(!ap.approvals.length)h+='<small>없음</small>';
 const[,pj]=await api('/v1/projects');for(const p of pj.projects){const[,t]=await api('/v1/projects/'+p.id+'/tasks');
  h+='<h4>'+esc(p.name)+' <small>진행 '+p.counts.in_progress+' · 승인 '+p.counts.pending_approval+' · 할 일 '+p.counts.todo+'</small></h4>';
  for(const k of t.tasks)h+='<div class=c><b>'+esc(k.id)+'</b> '+esc(k.title)+'<br><small>'+esc(k.list)+' · 프레임 '+esc(k.progress.frames)+' · 클립 '+esc(k.progress.clips)+'</small></div>'}
 app.innerHTML=h}
load();setInterval(load,15000)
</script>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj, ctype="application/json; charset=utf-8"):
        if isinstance(obj, (dict, list)):
            obj = {"api": 1, "updated_at": now(), **obj} if isinstance(obj, dict) and "api" not in obj else obj
            b = json.dumps(obj, ensure_ascii=False).encode()
        else:
            b = obj.encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n > 4096:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self.send(200, PAGE, "text/html; charset=utf-8")
        did, dev = auth(self)
        if not dev:
            return self.send(401, {"error": "unauthorized"})
        if u.path == "/v1/summary":
            return self.send(200, summary(dev))
        if u.path == "/v1/projects":
            return self.send(200, {"projects": [project_view(p) for p in sorted(projects(), key=lambda p: -p.get("priority", 0))]})
        m = re.match(r"^/v1/projects/([a-z0-9-]{1,40})/tasks$", u.path)
        if m:
            if not any(p["id"] == m.group(1) for p in projects()):
                return self.send(404, {"error": "no_such_project"})
            lst = parse_qs(u.query).get("list", [None])[0]
            if lst not in (None, "in_progress", "todo", "pending_approval"):
                return self.send(400, {"error": "bad_list"})
            its = [i for i in map(item, episodes(m.group(1))) if visible(i) and (lst is None or i["list"] == lst)]
            its.sort(key=lambda i: (-i["priority"], i["id"]))
            return self.send(200, {"project_id": m.group(1), "tasks": [
                {k: i[k] for k in ("id", "short", "title", "list", "next", "priority", "progress", "updated_at")} for i in its]})
        if u.path == "/v1/approvals":
            return self.send(200, {"approvals": approvals(dev)})
        m = re.match(r"^/v1/tasks/([A-Z]\d{2}-\d{1,2})$", u.path)
        if m and m.group(1) in episodes():
            it = item(m.group(1)); it["allowed_commands"] = allowed(it, dev)
            return self.send(200, it)
        self.send(404, {"error": "not_found"})

    def do_POST(self):
        u = urlparse(self.path)
        try:
            b = self.body()
        except Exception:
            return self.send(400, {"error": "invalid_json"})
        if u.path == "/v1/devices/register":
            code, obj = register(b, self.client_address[0]); return self.send(code, obj)
        did, dev = auth(self)
        if not dev:
            return self.send(401, {"error": "unauthorized"})
        m = re.match(r"^/v1/tasks/([A-Z]\d{2}-\d{1,2})/command$", u.path)
        if not m:
            return self.send(404, {"error": "not_found"})
        code, obj = command(m.group(1), b, did, dev)
        self.send(code, obj)


def cmd_serve(a):
    if not VIDEOS and not jload("projects", None):
        sys.exit("no video folder: run server/media_setup.py use <folder> (see workers/media/README.md)")
    os.makedirs(HOME, exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    print(f"작업 서버 시작: http://{a.host}:{a.port}   (기기 등록: python3 produce_daemon.py pair --name <이름> --kind android|esp32 [--verified])", flush=True)
    if a.host not in ("127.0.0.1", "localhost"):
        print("주의: LAN에 열려 있습니다. 기기 토큰 외에는 방어선이 없으니 신뢰하는 네트워크에서만 쓰세요.", flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="c", required=True)
    s = sub.add_parser("serve"); s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8765); s.set_defaults(f=cmd_serve)
    p = sub.add_parser("pair"); p.add_argument("--name", required=True); p.add_argument("--kind", choices=["android", "web", "esp32"], required=True)
    p.add_argument("--verified", action="store_true", help="본인 확인(생체 인증 등)이 되는 기기: 시작/승인 허용"); p.set_defaults(f=cmd_pair)
    sub.add_parser("devices").set_defaults(f=cmd_devices)
    r = sub.add_parser("revoke"); r.add_argument("device_id"); r.set_defaults(f=cmd_revoke)
    a = ap.parse_args(); a.f(a)


if __name__ == "__main__":
    main()
