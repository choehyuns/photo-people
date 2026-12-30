"""사진을 인물별로 나누는 화면. 이 컴퓨터 안(127.0.0.1)에서만 열리고, 주소에 든 열쇠가 있어야 한다. 원본은 읽기만 한다.
실행: python -B server.py [--open] [포트]. --open 은 브라우저까지 연다"""
import sys; sys.dont_write_bytecode = True
import hashlib, json, pathlib, subprocess, secrets, socketserver, sqlite3, threading, time, traceback, urllib.parse, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import deliver, group
from common import HERE, LOCK, MAC, WINDOWS, WORK, add_project, projects

KEYS = dict(asg=("face",), person=("id",), nope=("face", "pid"), diff=("a", "b"), rcpt=("id",))
C, IDX, P = None, {}, None   # 지금 열린 프로젝트의 저장소, 사진 목록, 프로젝트
OUT = dict(on=False, done=0, total=0, bytes=0, all=0, t0=0, msg="", bad=[], note=[], dir="", stop=False)
PAGE = hashlib.sha256((HERE / "page.html").read_bytes()).hexdigest()[:12]   # 화면 파일이 바뀌면 열린 화면이 스스로 새로고침한다
JOB, REV, CACHE = dict(on=False, done=0, total=0, note="", error="", t0=0, base=0), [1], {}


class Edit:
    """바꾸기 전 줄을 적어 두고 바꾼다. 되돌리기는 적어 둔 줄을 그대로 다시 넣는다. 동작 하나가 통째로 저장되거나 통째로 취소된다."""
    def __init__(self, label): self.label, self.old = label, {}
    def __enter__(self): C.execute("begin"); return self
    def __exit__(self, kind, *_):
        if kind: C.execute("rollback"); return
        if self.old: C.execute("delete from log where undone=1"); C.execute("insert into log(label,before) values(?,?)", (self.label, json.dumps([[t, k, r] for (t, k), r in self.old.items()], ensure_ascii=False)))
        C.execute("commit")
    def keep(self, t, *k):
        if (t, k) not in self.old: r = C.execute(f"select * from {t} where " + " and ".join(x + "=?" for x in KEYS[t]), k).fetchone(); self.old[t, k] = r and list(r)
    def put(self, t, *v): self.keep(t, *v[:len(KEYS[t])]); C.execute(f"insert or replace into {t} values({','.join('?' * len(v))})", v)
    def cut(self, t, *k): self.keep(t, *k); C.execute(f"delete from {t} where " + " and ".join(x + "=?" for x in KEYS[t]), k)
    def new(self, t):   # 지운 번호는 다시 쓰지 않는다. 되돌리기로 살아날 수 있어서다
        r = C.execute("select seq from sqlite_sequence where name=?", (t,)).fetchone(); return (r[0] if r else 0) + 1


def show(p):
    """프로젝트를 연다. 마지막에 연 것은 다음에 켤 때 다시 열린다."""
    global C, IDX, P
    if JOB["on"] or OUT["on"]: raise ValueError("분석이나 복사가 끝난 뒤에 바꿀 수 있습니다")
    if C: C.close()
    C, IDX, P = p.connect(), p.index(), p; JOB.update(note="", error=""); OUT.update(msg="", bad=[], note=[]); CACHE.clear(); (WORK / "last").write_text(p.id)


def ask_folder():
    """폴더 고르기 창. 취소하면 빈 값."""
    if not MAC:   # 창은 주 스레드가 필요해서 따로 띄운다
        code = "import sys,tkinter as t;from tkinter import filedialog as f;sys.stdout.reconfigure(encoding='utf8');r=t.Tk();r.withdraw();r.attributes('-topmost',True);print(f.askdirectory(parent=r,title='인물별로 나눌 사진 폴더를 고르세요'))"
        return subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, encoding="utf8").stdout.strip()
    r = subprocess.run(["osascript", "-e", 'tell current application to activate', "-e", 'POSIX path of (choose folder with prompt "인물별로 나눌 사진 폴더를 고르세요")'], capture_output=True, text=True); return r.stdout.strip()


def backup(tag): C.execute("vacuum into ?", (str(P.dir / time.strftime(f"{tag}_%m%d_%H%M%S.db")),))


def undo():
    r = C.execute("select * from log where undone=0 order by id desc limit 1").fetchone()
    if not r: return dict(error="되돌릴 것이 없습니다")
    C.execute("begin")
    try:
        for t, k, row in json.loads(r["before"]):
            C.execute(f"delete from {t} where " + " and ".join(x + "=?" for x in KEYS[t]), k)
            if row: C.execute(f"insert into {t} values({','.join('?' * len(row))})", row)
        C.execute("update log set undone=1 where id=?", (r["id"],)); C.execute("commit")
    except BaseException: C.execute("rollback"); raise
    return dict(msg="되돌렸습니다: " + r["label"])


def name_of(p):
    r = C.execute("select name from person where id=?", (p,)).fetchone()
    if not r: raise KeyError("없는 인물입니다")
    return r["name"] or f"이름 없음 {p}"


def suggest(e, f, skip=()):
    """아니라고 답한 얼굴에 다음으로 가까운 사람을 다시 추천한다."""
    R, V = group.load(C, "f.id=?", (f,)); no = {r[0] for r in C.execute("select pid from nope where face=?", (f,))} | set(skip)
    s = group.rank(V[0], R[0]["photo"], group.centers(C), no); ok = s and s[0][0] >= group.HINT
    e.put("asg", f, None, "check", s[0][1] if ok else None, s[0][0] if s else 0)


def together(a, b):
    """두 묶음이 함께 나온 사진 수. 1장이라도 있으면 다른 사람일 가능성이 크다."""
    return C.execute("select count(*) from (select f.photo from asg a join face f on f.id=a.face where a.pid=? intersect select f.photo from asg a join face f on f.id=a.face where a.pid=?)", (a, b)).fetchone()[0]


def apart(a, b):
    """다른 사람으로 볼 만큼 함께 나왔으면 그 사진 수, 아니면 0. 영상 화면이나 거울에 비친 같은 사람, 잘못 잡힌 얼굴이 있어 몇 장은 봐준다."""
    n = together(a, b); few = min(C.execute("select count(distinct f.photo) from asg a join face f on f.id=a.face where a.pid=?", (x,)).fetchone()[0] for x in (a, b))
    return n if n > max(1, few * .05) else 0


def join(e, pid, others):
    """others 의 얼굴·추천·폴더를 pid 로 옮기고 others 를 없앤다."""
    for o in others:
        A, O = (C.execute("select * from person where id=?", (x,)).fetchone() for x in (pid, o))
        for r in C.execute("select * from asg where pid=?", (o,)).fetchall(): e.put("asg", r["face"], pid, r["st"], None, r["score"])
        for r in C.execute("select * from asg where sugg=?", (o,)).fetchall(): e.put("asg", r["face"], None, r["st"], pid, r["score"])
        for r in C.execute("select * from rcpt").fetchall():
            q = json.loads(r["pids"])
            if o in q: e.put("rcpt", r["id"], r["name"], json.dumps(sorted({pid if x == o else x for x in q})), r["mode"])
        if not A["name"] and O["name"]: e.put("person", pid, O["name"], A["hidden"])
        e.cut("person", o)


MINE = "(select id from person where name<>'' union select j.value from rcpt, json_each(rcpt.pids) j)"   # 이름을 붙였거나 폴더에 담은 사람


def act(b):
    a = b.get("do")
    if a == "add": show(add_project(b["path"])); return start(scan_only=True) if not IDX else {}
    if a == "open":
        p = next((p for p in projects() if p.id == b.get("id")), None)
        if not p: return dict(error="없는 사진 폴더입니다")
        show(p); return start(scan_only=True) if not IDX else {}
    if not P: return dict(error="먼저 사진 폴더를 골라 주세요")
    if b.get("cur") and b["cur"] != P.id: return dict(error="다른 창에서 사진 폴더를 바꿨습니다. 화면을 새로 고쳐 주세요")
    if a in ("name", "merge", "remove", "move", "yes", "no", "out", "undo", "reset") and JOB["on"] and JOB["note"] == "묶는 중": return dict(error="지금 묶는 중입니다. 잠시 뒤에 다시 눌러 주세요")
    if a == "reset":
        if JOB["on"] or OUT["on"]: return dict(error="분석이나 복사가 끝난 뒤에 할 수 있습니다")
        backup("before_reset"); group.reset(C, IDX); return dict(msg="백업한 뒤 처음부터 다시 묶었습니다")
    faces = [int(x) for x in b.get("faces", [])]; pid = b.get("pid"); pid = int(pid) if pid is not None else None
    if a == "undo": return undo()
    if a == "runall": return start()
    if pid is not None: name_of(pid)
    for f in faces:
        if not C.execute("select 1 from face where id=?", (f,)).fetchone(): return dict(error="없는 얼굴입니다")
    if a == "name":
        n = " ".join(str(b.get("name", "")).split())[:40]; r = C.execute("select * from person where id=?", (pid,)).fetchone()
        if n == r["name"]: return {}
        same = n and C.execute("select id from person where name=? and id<>?", (n, pid)).fetchone(); f = n and C.execute("select * from rcpt where name=?", (n,)).fetchone()
        if same:   # 이미 있는 이름은 같은 사람으로 보고 합친다. 함께 찍힌 사진이 많을 때만 화면에서 물어본다
            if k := apart(same[0], pid): return dict(same=same[0], together=k)
            with Edit(f"'{n}'에 합치기") as e: join(e, same[0], [pid])
            return dict(pid=same[0], msg=f"'{n}'에 합쳤습니다. 다른 분이면 되돌리기를 누르세요")
        if f:   # 폴더 이름을 적었으면 이름이 아니라 폴더에 담는다
            with Edit(f"'{n}' 폴더에 1명 담기") as e: e.put("person", pid, "", r["hidden"]); e.put("rcpt", f["id"], f["name"], json.dumps(sorted(set(json.loads(f["pids"])) | {pid})), f["mode"])
            return dict(msg=f"'{n}' 폴더에 담았습니다")
        with Edit(f"이름 '{n}'" if n else "이름 지우기") as e: e.put("person", pid, n, r["hidden"])
        return {}
    if a == "hide":
        r = C.execute("select * from person where id=?", (pid,)).fetchone()
        with Edit("숨기기 바꿈") as e: e.put("person", pid, r["name"], int(not r["hidden"]))
        return {}
    if a == "merge":   # others(여러 묶음)를 pid 한 사람으로. 되돌리기 한 번으로 모두 풀린다
        L = list(dict.fromkeys(int(x) for x in (b.get("others") or [b["other"]]) if int(x) != pid)); [name_of(x) for x in L]
        if not L: return dict(error="같은 묶음입니다")
        odd = {x: n for x in L if (n := apart(pid, x))}
        if odd and not b.get("force"): return dict(together=sum(odd.values()), odd=list(odd))
        with Edit(f"{len(L)}묶음 → {name_of(pid)} 합치기") as e: join(e, pid, L)
        return dict(msg=f"{name_of(pid)}에 합쳤습니다")
    if a == "unite":   # 같은 사람이 폴더에 여러 묶음으로 들어간 것을 한 사람으로
        r = C.execute("select * from rcpt where id=?", (int(b["id"]),)).fetchone()
        if not r: return dict(error="없는 폴더입니다")
        L = [x for x in json.loads(r["pids"]) if C.execute("select 1 from person where id=?", (x,)).fetchone()]; L += [x[0] for x in C.execute("select id from person where name=?", (r["name"],)) if x[0] not in L]
        if len(L) < 2: return dict(error="합칠 묶음이 하나뿐입니다")
        size = dict(tuple(x) for x in C.execute("select pid,count(*) from asg group by pid")); L.sort(key=lambda x: (C.execute("select name from person where id=?", (x,)).fetchone()[0] == r["name"], size.get(x, 0)), reverse=True)
        n = sum(apart(L[0], x) for x in L[1:])
        if n and not b.get("force"): return dict(together=n)
        with Edit(f"'{r['name']}' 폴더를 한 사람으로 합치기") as e:
            join(e, L[0], L[1:]); p = C.execute("select * from person where id=?", (L[0],)).fetchone(); e.put("person", L[0], r["name"], p["hidden"]); e.put("rcpt", r["id"], r["name"], json.dumps([L[0]]), r["mode"])
        return dict(pid=L[0], msg=f"'{r['name']}' 한 사람으로 합쳤습니다")
    if a == "differ":
        x, y = sorted((pid, int(b["other"])))
        with Edit("다른 사람으로 표시") as e: e.put("diff", x, y)
        return {}
    if not faces and a in ("remove", "move", "yes", "no", "out"): return dict(error="얼굴을 먼저 고르세요")
    if a == "remove":
        with Edit(f"얼굴 {len(faces)}개 빼기") as e:
            for f in faces:
                r = C.execute("select pid from asg where face=?", (f,)).fetchone()
                if r and r["pid"]: e.put("nope", f, r["pid"])
                e.put("asg", f, None, "check", None, 0)
            for f in faces: suggest(e, f)
        return dict(msg="빼서 '확인 필요'로 옮겼습니다")
    if a in ("move", "yes"):
        with Edit(f"얼굴 {len(faces)}개 " + ("옮기기" if a == "move" else "확인")) as e:
            if pid is None: pid = e.new("person"); e.put("person", pid, " ".join(str(b.get("name", "")).split())[:40], 0)
            for f in faces: e.cut("nope", f, pid); e.put("asg", f, pid, "user", None, None)
        return dict(pid=pid)
    if a == "no":
        with Edit("아니라고 답함") as e:
            for f in faces:
                if pid is not None: e.put("nope", f, pid)
                suggest(e, f)
        return {}
    if a == "out":
        with Edit(f"얼굴 {len(faces)}개 분류 안 함") as e:
            for f in faces: e.put("asg", f, None, "out", None, None)
        return {}
    if a == "rcpt":
        q = sorted({int(x) for x in b["pids"]}); [name_of(x) for x in q]; n = " ".join(str(b.get("name", "")).split())[:40]
        if not n or not q: return dict(error="폴더 이름과 사람을 정해 주세요")
        if C.execute("select 1 from rcpt where name=? and id<>?", (n, b.get("id") or 0)).fetchone(): return dict(error="같은 이름의 폴더가 있습니다")
        with Edit(f"받을 사람 '{n}'") as e: e.put("rcpt", b.get("id") or e.new("rcpt"), n, json.dumps(q), (old[0] if (old := C.execute("select mode from rcpt where id=?", (b.get("id"),)).fetchone()) else "rep"))
        return {}
    if a == "folder":
        q = {int(x) for x in b["pids"]}; [name_of(x) for x in q]; n = " ".join(str(b.get("name", "")).split())[:40]
        if not n or not q: return dict(error="폴더 이름과 사람을 정해 주세요")
        r = C.execute("select * from rcpt where name=?", (n,)).fetchone()
        with Edit(f"'{n}' 폴더에 {len(q)}명 담기") as e: e.put("rcpt", r["id"] if r else e.new("rcpt"), n, json.dumps(sorted(q | set(json.loads(r["pids"]) if r else []))), r["mode"] if r else "rep")
        return dict(msg=f"'{n}' 폴더에 {len(q)}명을 담았습니다")
    if a == "mode":
        r = C.execute("select * from rcpt where id=?", (int(b["id"]),)).fetchone(); m = str(b.get("mode"))
        if not r or m.removesuffix("-nobg") not in deliver.MODES: return dict(error="없는 폴더나 범위입니다")
        with Edit(f"'{r['name']}' 전달 범위") as e: e.put("rcpt", r["id"], r["name"], r["pids"], m)
        return {}
    if a == "copy": return send(str(b.get("token")))
    if a == "copystop": OUT["stop"] = True; return {}
    if a == "unfold":
        r = C.execute("select * from rcpt where id=?", (int(b["id"]),)).fetchone(); q = set(json.loads(r["pids"])) if r else set(); L = q & {int(x) for x in b["pids"]}
        if not L: return dict(error="그 폴더에 담긴 사람이 아닙니다")
        with Edit(f"'{r['name']}' 폴더에서 {len(L)}명 빼기") as e: e.put("rcpt", r["id"], r["name"], json.dumps(sorted(q - L)), r["mode"])
        return dict(msg=f"'{r['name']}' 폴더에서 뺐습니다")
    if a == "intofolder":   # 폴더와 이름이 같은데 폴더에 없는 사람을 그 폴더로 옮긴다
        r = C.execute("select * from person where id=?", (pid,)).fetchone(); f = C.execute("select * from rcpt where name=?", (r["name"],)).fetchone()
        if not f: return dict(error="같은 이름의 폴더가 없습니다")
        with Edit(f"'{f['name']}' 폴더에 1명 담기") as e: e.put("person", pid, "", r["hidden"]); e.put("rcpt", f["id"], f["name"], json.dumps(sorted(set(json.loads(f["pids"])) | {pid})), f["mode"])
        return dict(msg=f"'{f['name']}' 폴더에 담았습니다")
    if a == "rcptdel":
        with Edit("받을 사람 지우기") as e: e.cut("rcpt", int(b["id"]))
        return {}
    return dict(error="모르는 동작입니다")


def send(token):
    """화면에서 본 표와 지금 목록이 같을 때만 복사한다."""
    if OUT["on"]: return dict(error="이미 복사하고 있습니다")
    if JOB["on"]: return dict(error="분석이 끝난 뒤에 복사할 수 있습니다")
    J, idx, L = P, IDX, deliver.plan(P, C, IDX)
    if L["token"] != token: return dict(error="표를 보신 뒤에 내용이 바뀌었습니다. 새 표를 확인하고 다시 눌러 주세요")
    if not L["copies"]: return dict(error="복사할 사진이 없습니다")
    if not L["fits"]: return dict(error="남은 공간이 모자랍니다")
    root = deliver.target(J.dest); OUT.update(on=True, done=0, total=L["copies"], bytes=0, all=L["bytes"], t0=time.time(), msg="", bad=[], note=[], dir=str(root), stop=False)
    def on(n, b): OUT.update(done=n, bytes=b); REV[0] += 1
    def work():
        try: r = deliver.copy(J, L, idx, root, on, lambda: OUT["stop"]); OUT.update(bad=r["bad"][:20], note=r["note"][:20], msg=f"복사 끝: 폴더 {r['folders']}개, 사진 {r['files']}장" + (". 확인할 문제가 있습니다" if r["bad"] else ". 모두 원본과 같고, 빠진 사진이 없습니다"))
        except Exception as e:
            if not isinstance(e, InterruptedError): traceback.print_exc()
            OUT.update(msg="복사가 끝나지 않았습니다", bad=[str(e)])
        finally: OUT["on"] = False; REV[0] += 1
    threading.Thread(target=work).start(); return {}


def start(scan_only=False):
    """사진 목록을 새로 훑고, 새 사진만 분석한 뒤 묶는다."""
    if OUT["on"]: return dict(error="복사가 끝난 뒤에 할 수 있습니다")
    if JOB["on"]: return dict(error="이미 분석하고 있습니다")
    JOB.update(on=True, done=0, total=0, note="사진 목록 만드는 중", error="", t0=time.time(), base=0); REV[0] += 1; first = [True]; c, p = C, P
    def on(d, n):
        if first[0]: first[0] = False; JOB.update(base=d, t0=time.time())
        JOB.update(done=d, total=n, note="얼굴 찾는 중"); REV[0] += 1
    def count(n): JOB.update(done=n); REV[0] += 1
    def work():
        global IDX
        try:
            idx = p.scan(count)
            with LOCK: IDX = idx
            REV[0] += 1
            if not scan_only:
                import faces
                faces.analyze(c, p.src, idx, sorted((k for k in idx if not idx[k].get("gone")), key=lambda k: idx[k]["t"]), on=on); JOB["note"] = "묶는 중"; REV[0] += 1
                group.run(c, idx)
            JOB["note"] = "끝남"
        except Exception as e: traceback.print_exc(); JOB["error"] = str(e)
        finally: JOB["on"] = False; REV[0] += 1
    threading.Thread(target=work, daemon=True).start(); return {}


def state():
    L = [dict(id=p.id, name=p.name) for p in projects()]
    if not P: return dict(projects=L, cur=None, persons=[], n={}, rcpt=[], seen=0, all=0)
    n = {r[0]: r[1:] for r in C.execute("select a.pid,count(*),count(distinct f.photo),sum(a.st='user') from asg a join face f on f.id=a.face where a.pid is not null group by a.pid")}
    cover = {}
    for p, f, _ in C.execute("select a.pid,f.id,max((f.det>=.85)*(1-min(1,abs(f.yaw)*2))*min(f.px,250)*min(1,f.sharp*20)) from asg a join face f on f.id=a.face where a.pid is not null group by a.pid"): cover[p] = f
    q = group.clear(C)
    W = [dict(dim=q[r["id"]] < group.CLEAR, id=r["id"], name=r["name"], hidden=r["hidden"], faces=n[r["id"]][0], photos=n[r["id"]][1], sure=n[r["id"]][2], cover=cover[r["id"]]) for r in C.execute("select * from person") if r["id"] in n]
    st = {r[0]: r[1] for r in C.execute("select case when st='check' and sugg is null then 'lost' else st end,count(*) from asg group by 1")}; last = C.execute("select * from log order by id desc limit 1").fetchone(); u = C.execute("select label from log where undone=0 order by id desc limit 1").fetchone()
    st["mine"] = C.execute(f"select count(*) from asg where st='check' and sugg in {MINE}").fetchone()[0]
    R = []
    for r in C.execute("select * from rcpt order by id"):
        q = json.loads(r["pids"]); m = C.execute(f"select count(distinct f.photo) from asg a join face f on f.id=a.face where a.pid in ({','.join('?' * len(q))})", q).fetchone()[0]; R.append(dict(id=r["id"], name=r["name"], pids=q, photos=m, mode=r["mode"]))
    live = [k for k in IDX if not IDX[k].get("gone")]; done = dict(tuple(r) for r in C.execute("select id,n from photo"))
    return dict(projects=L, cur=dict(id=P.id, name=P.name, src=str(P.src)), broken=sum(v < 0 for v in done.values()), places=len({IDX[k]["folder"] for k in live}), persons=sorted(W, key=lambda p: (not p["name"], -p["photos"], p["id"])), n=st, rcpt=R, saved=last and last["ts"][11:], undo=u and u["label"], seen=sum(k in done for k in live), all=len(live))


def facts(sql, args=()): return [dict(id=r["id"], photo=r["photo"], box=[r["x"], r["y"], r["w"], r["h"]], st=r["st"], sugg=r["sugg"], score=r["score"], big=round(r["big"], 3), shot=IDX[r["photo"]]["shot"], folder=IDX[r["photo"]]["folder"], name=pathlib.PurePath(IDX[r["photo"]]["path"]).name) for r in C.execute("select f.id,f.photo,f.x,f.y,f.w,f.h,f.big,a.st,a.sugg,a.score from asg a join face f on f.id=a.face where " + sql, args)]


def get(path, q):
    if path == "": return (HERE / "page.html").read_bytes(), "text/html; charset=utf-8"
    kind, _, k = path.partition("/")
    if kind in ("face", "thumb", "photo"):   # 주소에 프로젝트 번호가 들어 있어 다른 폴더의 그림과 섞이지 않는다
        pid, _, k = k.partition("/")
        with LOCK:
            if not P or pid != P.id: return None
            p, idx = P, IDX
            if kind == "face": r = C.execute("select jpg from face where id=?", (int(k),)).fetchone(); return r and (r[0], "image/jpeg")
            if k not in idx: return None
            r = C.execute("select thumb from pic where id=?", (k,)).fetchone() if kind == "thumb" else None
        if r: return r[0], "image/jpeg"
        f = p.pick and p.pick / "preview" / f"{k}.jpg"
        if f and f.exists(): return f.read_bytes(), "image/jpeg"
        import faces
        return faces.jpg(faces.shrink(faces.read(p.path(idx, k)), 2048 if kind == "photo" else 560), 86), "image/jpeg"
    with LOCK:
        if kind == "state":
            if q.get("rev") == str(REV[0]): return dict(rev=REV[0])
            if CACHE.get("rev") != REV[0] and not (JOB["on"] and "s" in CACHE and time.time() - CACHE["at"] < 5 and CACHE.get("edit") == CACHE.get("seen")): CACHE.update(rev=REV[0], at=time.time(), s=state(), seen=CACHE.get("edit"))
            return dict(CACHE["s"], rev=REV[0], job=JOB, out=OUT, now=time.time(), page=PAGE)
        if not P: return None
        if kind == "person": return dict(faces=sorted(facts("a.pid=?", (int(k),)), key=lambda f: IDX[f["photo"]]["t"]))
        if kind == "near":
            t, _, i = k.partition("/"); r = C.execute("select pids from rcpt where id=?", (int(i),)).fetchone() if t == "r" else None
            return group.near(C, [int(i)] if t == "p" else json.loads(r[0]) if r else [], t == "p")
        if kind == "places":   # 사진 폴더별로 누가 몇 장 나왔는지
            out = {}
            for p, f in C.execute("select distinct a.pid,f.photo from asg a join face f on f.id=a.face where a.pid is not null"):
                d = out.setdefault(IDX[f]["folder"], {}); d[p] = d.get(p, 0) + 1
            return dict(places=out)
        if kind == "check": return dict(faces=facts("a.st='check' and a.sugg in " + MINE + " order by a.score desc limit 200"))
        if kind == "lost": return dict(faces=facts("(a.st='out' or a.st='check' and a.sugg is null) order by a.st, f.px desc limit 600"))
        if kind == "plan": return deliver.plan(P, C, IDX)
        if kind == "pairs": mine = {r[0] for r in C.execute("select * from " + MINE)}; X = group.lookalikes(C, mine, 10**6); return dict(pairs=X[:60], mine=sum(x[1] in mine or x[2] in mine for x in X), all=len(X))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, body, kind="application/json; charset=utf-8", code=200):
        if not isinstance(body, bytes): body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, max-age=3600" if kind == "image/jpeg" else "no-store"); self.send_header("Referrer-Policy", "no-referrer"); self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'"); self.end_headers(); self.wfile.write(body)
    def path_ok(self):
        u = urllib.parse.urlsplit(self.path); p = urllib.parse.unquote(u.path).lstrip("/").split("/", 1); port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or len(p) < 2 or not secrets.compare_digest(p[0].encode(), KEY.encode()): return None
        return p[1], dict(urllib.parse.parse_qsl(u.query))
    def do_GET(self):
        x = self.path_ok()
        try: r = x and get(*x)
        except (ValueError, FileNotFoundError): r = None
        except Exception as e: traceback.print_exc(); return self.reply(dict(error=str(e)), code=500)
        if r is None: return self.reply(dict(error="없습니다"), code=404)
        self.reply(*r) if isinstance(r, tuple) else self.reply(r)
    def do_POST(self):
        x = self.path_ok()
        if not x or x[0] != "act": return self.reply(dict(error="없습니다"), code=404)
        try:
            if x[0] == "act" and self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin": return self.reply(dict(error="막힌 요청입니다"), code=403)
            b = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 2_000_000)))
            if b.get("do") == "ask": return self.reply(dict(path=ask_folder()))   # 창을 기다리는 동안 다른 요청을 막지 않는다
            with LOCK: r = act(b); REV[0] += 1; CACHE["edit"] = REV[0]
            self.reply(r)
        except (KeyError, ValueError, TypeError) as e: self.reply(dict(error=str(e).strip("'") or "잘못된 요청입니다"))
        except Exception as e: traceback.print_exc(); self.reply(dict(error=str(e)))


class Site(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS   # 윈도우에서는 켜 두면 두 프로그램이 같은 포트를 잡는다
    def server_bind(self):   # 기본 동작은 컴퓨터 이름을 찾느라 수십 초 멈출 수 있어 건너뛴다
        socketserver.TCPServer.server_bind(self); self.server_name, self.server_port = self.server_address[:2]


def already_open():
    """이미 켜져 있으면 그 주소."""
    try:
        url = (WORK / "url.txt").read_text().strip()
        with urllib.request.urlopen(url + "state", timeout=3) as r: return url if r.status == 200 else ""
    except (OSError, ValueError): return ""


def main():
    global KEY
    show_it = "--open" in sys.argv; ports = [int(x) for x in sys.argv[1:] if x.isdigit()]
    if show_it and (url := already_open()): return webbrowser.open(url)
    WORK.mkdir(exist_ok=True); f = WORK / "key"
    if not f.exists(): f.write_text(secrets.token_hex(16))
    KEY = f.read_text().strip()
    for port in range(ports[0] if ports else 8790, 8800):
        try: s = Site(("127.0.0.1", port), H); break
        except OSError: continue
    else: raise SystemExit("쓸 수 있는 포트가 없습니다. 다른 창에서 켜 둔 프로그램을 닫고 다시 해 주세요")
    L = projects(); last = (WORK / "last").read_text().strip() if (WORK / "last").exists() else ""
    if L: show(next((p for p in L if p.id == last), L[0]))
    (WORK / "url.txt").write_text(f"http://127.0.0.1:{port}/{KEY}/"); print("화면 주소는 work/url.txt 에 있습니다", flush=True)
    if show_it: threading.Timer(.5, webbrowser.open, [f"http://127.0.0.1:{port}/{KEY}/"]).start()
    s.serve_forever()


if __name__ == "__main__": main()
