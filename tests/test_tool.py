"""묶기·저장·합치기·되돌리기 점검. 가짜 얼굴로 하므로 사진도 모델도 필요 없다."""
import sys; sys.dont_write_bytecode = True
import json, shutil, sqlite3
import fake
import group, server
ROOT, J, TRUTH = fake.project(); src = J.connect(); c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False); src.backup(c); src.close(); c.row_factory = sqlite3.Row
server.C, server.IDX, server.P = c, J.index(), J
if c.execute("select 1 from face where id not in (select face from asg)").fetchone(): group.run(c, server.IDX)
snap = lambda: {t: sorted(map(tuple, c.execute(f"select * from {t}"))) for t in server.KEYS}
n = c.execute("select count(*) from face").fetchone()[0]; whole = lambda: c.execute("select count(*) from asg a join face f on f.id=a.face").fetchone()[0] == n and not c.execute("select 1 from asg where pid is not null and pid not in (select id from person)").fetchone()
assert whole()
assert not c.execute("select 1 from asg a join face f on f.id=a.face where a.pid not null group by a.pid,f.photo having count(*)>1").fetchone(), "자동 묶음에서 한 사진에 같은 사람이 두 번"
G = {}
for f, p in c.execute("select face,pid from asg where pid not null"): G.setdefault(p, set()).add(TRUTH[f])
assert all(len(v) == 1 for v in G.values()) and fake.PEOPLE <= len(G) <= fake.PEOPLE + 3, "묶음에 다른 사람이 섞였거나 너무 잘게 나뉨"
P = [r["id"] for r in server.state()["persons"]]; a, b = P[:2]; f = [r["id"] for r in server.facts("a.pid=?", (a,))][:3]; q = server.facts("a.st='check' and a.sugg is not null order by a.score desc limit 1")[0]
assert server.together(a, b) and server.act(dict(do="merge", pid=a, other=b))["together"], "함께 나온 두 사람은 경고해야 한다"
R0 = {r[0] for r in c.execute("select id from rcpt")}; undos = c.execute("select count(*) from log where undone=0").fetchone()[0]
steps = [dict(do="name", pid=a, name=" 시험  이름 "), dict(do="rcpt", name="시험 폴더", pids=[a, b]), dict(do="merge", pid=a, other=b, force=True), dict(do="remove", faces=f), dict(do="move", faces=f, name="새 사람"), dict(do="yes", faces=[q["id"]], pid=P[3]), dict(do="no", faces=[q["id"]], pid=P[3]), dict(do="out", faces=f), dict(do="hide", pid=a), dict(do="folder", name="시험 모둠", pids=[P[4], P[5]]), dict(do="differ", pid=P[4], other=P[5])]
S = [snap()]
for s in steps:
    r = server.act(s); assert not r.get("error"), (s, r); assert whole(), s; assert snap() != S[-1], s; S.append(snap())
assert c.execute("select name from person where id=?", (a,)).fetchone()[0] == "시험 이름"
assert json.loads(c.execute("select pids from rcpt where name='시험 폴더'").fetchone()[0]) == [a]
sure = [tuple(r) for r in c.execute("select * from asg where st in ('user','out')")]; keep = snap()["person"]
for s in reversed(S[:-1]): server.act(dict(do="undo")); assert snap() == s
assert undos or server.act(dict(do="undo")).get("error")
for s in steps[:6]: server.act(s)
sure = {tuple(r)[:3] for r in c.execute("select * from asg where st in ('user','out')")}; names = {tuple(r) for r in c.execute("select id,name from person where name<>''")}
group.run(c, server.IDX); assert whole() and sure <= {tuple(r)[:3] for r in c.execute("select * from asg")} and names <= {tuple(r) for r in c.execute("select id,name from person")}
server.CACHE.clear(); server.CACHE["edit"] = 1; server.JOB["on"] = True; assert "persons" in server.get("state", {}) and server.act(dict(do="hide", pid=P[0], cur="다른것"))["error"]; server.JOB["on"] = False   # 켜자마자 분석을 눌러도 화면이 나온다
for s in (dict(do="name", pid=99999, name="x"), dict(do="move", faces=[10**9]), dict(do="remove", faces=[]), dict(do="?")):
    try: assert server.act(s).get("error"), s
    except KeyError: pass
# 받을 사람을 먼저 고르고 담기: 한 사람의 묶음을 둘로 갈라 놓으면 추천 맨 앞에 나와야 한다
P = [r["id"] for r in server.state()["persons"] if not r["name"]]; a = P[0]; half = [r["id"] for r in server.facts("a.pid=?", (a,))][::2]; b = server.act(dict(do="move", faces=half))["pid"]
for f in half: c.execute("delete from nope where face=?", (f,))
assert server.get(f"near/p/{a}", {})["close"][0] == b, "갈라진 같은 사람이 맨 앞에 없음"
server.act(dict(do="folder", name="일행", pids=[a])); r = c.execute("select id from rcpt where name='일행'").fetchone()[0]; N = server.get(f"near/r/{r}", {}); assert N["close"][0] == b and N["along"] and a not in N["along"]
assert "폴더" in server.act(dict(do="name", pid=b, name="일행"))["msg"] and json.loads(c.execute("select pids from rcpt where id=?", (r,)).fetchone()[0]) == sorted([a, b]) and not c.execute("select name from person where id=?", (b,)).fetchone()[0], "폴더 이름을 적으면 폴더에 담겨야 한다"
server.act(dict(do="undo")); assert json.loads(c.execute("select pids from rcpt where id=?", (r,)).fetchone()[0]) == [a]
c.execute("update person set name='일행' where id=?", (b,)); assert not server.act(dict(do="intofolder", pid=b)).get("error"); assert not server.act(dict(do="unfold", id=r, pids=[b])).get("error") and server.act(dict(do="unfold", id=r, pids=[b])).get("error")
assert sum(len(v) for v in server.get("places", {})["places"].values()) >= fake.PEOPLE
# 여러 묶음으로 나뉜 한 사람: 같은 이름을 붙이면 폴더가 생기지 않고 합쳐진다. 함께 1장 나온 정도는 봐준다
L = [r["id"] for r in server.state()["persons"] if not r["name"] and r["id"] not in (a, b)]; x = max(L, key=lambda p: len(server.facts("a.pid=?", (p,)))); F = [r["id"] for r in server.facts("a.pid=?", (x,))]
y, z = (server.act(dict(do="move", faces=F[i::3]))["pid"] for i in (1, 2)); folders = c.execute("select count(*) from rcpt").fetchone()[0]; before = snap()
q = c.execute("select f.photo from asg a join face f on f.id=a.face where a.pid=? limit 1", (x,)).fetchone()[0]; one = c.execute("select f.id from asg a join face f on f.id=a.face where a.pid=? limit 1", (y,)).fetchone()[0]; was = c.execute("select photo from face where id=?", (one,)).fetchone()[0]; c.execute("update face set photo=? where id=?", (q, one))
server.act(dict(do="name", pid=x, name="주인공")); assert server.act(dict(do="name", pid=y, name="주인공"))["pid"] == x and c.execute("select count(*) from rcpt").fetchone()[0] == folders, "같은 이름은 합쳐져야 한다"
server.act(dict(do="undo")); server.act(dict(do="undo")); assert snap() == before
assert not server.act(dict(do="merge", pid=x, others=[y, z])).get("together") and len(server.facts("a.pid=?", (x,))) == len(F); server.act(dict(do="undo")); assert snap() == before, "한 번에 되돌아가야 한다"
other = next(p for p in L if p != x and server.apart(x, p)); r = server.act(dict(do="merge", pid=x, others=[y, other])); assert r["odd"] == [other] and snap() == before, "함께 많이 나온 사람은 물어봐야 한다"
server.act(dict(do="folder", name="주인공", pids=[y, z])); server.act(dict(do="folder", name="주인공", pids=[x])); u = server.act(dict(do="unite", id=c.execute("select id from rcpt where name='주인공'").fetchone()[0]))
assert len(server.facts("a.pid=?", (u["pid"],))) == len(F) and c.execute("select name from person where id=?", (u["pid"],)).fetchone()[0] == "주인공" and json.loads(c.execute("select pids from rcpt where name='주인공'").fetchone()[0]) == [u["pid"]]
c.execute("update face set photo=? where id=?", (was, one)); assert whole()
print("통과: 동작", len(steps), "가지, 되돌리기, 다시 묶어도 사람이 정한 것 유지, 자동 중복 0")
shutil.rmtree(ROOT)
