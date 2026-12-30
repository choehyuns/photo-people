"""전달 범위·폴더 이름·복사·대조 점검. 가짜 프로젝트를 임시 폴더에 만들어 실제로 복사해 본다."""
import sys; sys.dont_write_bytecode = True
import json, os, pathlib, shutil, sqlite3
import fake
import deliver as D, group
ROOT, J, _ = fake.project(); src = J.connect(); c = sqlite3.connect(":memory:", isolation_level=None); src.backup(c); src.close(); c.row_factory = sqlite3.Row; idx = J.index(); group.run(c, idx)
top = [r[0] for r in c.execute("select pid from asg where pid not null group by 1 order by count(*) desc limit 6")]
who = lambda k, P: {r[0] for r in c.execute(f"select a.pid from asg a join face f on f.id=a.face where f.photo=? and a.pid in ({','.join(map(str, P))})", (k,))}
for P in (top[:1], top[:3], top):
    A, x = D.choose(J, c, idx, P, "all"); R, _ = D.choose(J, c, idx, P, "rep"); B, _ = D.choose(J, c, idx, P, "big"); N, _ = D.choose(J, c, idx, P, "all-nobg"); g = D.bursts(J, c, idx)
    assert set(R) <= set(A) and set(B) <= set(A) and len(set(R)) == len(R) and set(A) - set(N) == x["small"]
    need = {(g[k][0], p) for k in A for p in who(k, P)}; assert need == {(g[k][0], p) for k in R for p in who(k, P)}, "대표만 골랐을 때 연사에서 빠진 사람이 있음"
used = set(); assert [D.safe(n, used) for n in ("신부: 친구, 1/2", "신부_ 친구, 1_2", "가족", "...", "CON", "a.")] == ["신부_ 친구, 1_2", "신부_ 친구, 1_2_2", "가족", "이름 없음", "CON_", "a"]
c.execute("delete from rcpt")
for n, p in (("시험: 가", top[:1]), ("시험: 가", top[1:2]), ("빈 폴더", [])): c.execute("insert into rcpt(name,pids,mode) values(?,?,'rep')", (n, json.dumps(p)))
P = D.plan(J, c, idx)
for f in P["folders"]: f["photos"] = f["photos"][:6]; f["bg_in"] = f["photos"][:1]
P["folders"][1]["photos"] += [k for k in P["folders"][0]["photos"] if k not in P["folders"][1]["photos"]][:2]   # 한 사진이 두 폴더에 들어가는 경우
for f in P["folders"]: f["names"] = D.names(idx, f["photos"])
T = ROOT / "결과"; T.mkdir()
try:
    root = D.target(T / "전달"); r = D.copy(J, P, idx, root); n = sum(len(f["photos"]) for f in P["folders"]); assert r == dict(files=n, folders=2, bad=[], note=[]), r
    assert D.target(T / "전달").name == "전달_2" and len((root / "전달_목록.csv").read_text("utf-8-sig").splitlines()) == n + 1
    for f in P["folders"][:2]:
        for k in f["photos"]: assert D.digest(root / f["dir"] / f["names"][k]) == D.digest(J.path(idx, k))
    left = [n for d, _, ns in os.walk(root) for n in ns if n.startswith('._')]; assert not left, '._ 파일이 남음'
    before = {k: ((s := os.stat(J.path(idx, k))).st_size, s.st_mtime_ns) for f in P["folders"] for k in f["photos"]}; sums = {k: k for k in before}; one = root / P["folders"][0]["dir"]; v = sorted(D.real(one))
    os.remove(one / v[0]); (one / "extra.jpg").write_bytes(b"x"); assert len(D.check(J, P, idx, root, sums, before)["bad"]) == 2, "빠진 사진과 남는 파일을 잡아야 한다"
    try: D.copy(J, P, idx, root); raise SystemExit("덮어쓰기를 막지 못함")
    except FileExistsError: pass
    try: D.copy(J, P, idx, T / "멈춤", stop=lambda: True); raise SystemExit("멈추지 않음")
    except InterruptedError: pass
finally: shutil.rmtree(ROOT)
print("통과: 범위 고르기, 폴더 이름, 복사", n, "장 대조, 빠짐·남음 찾기, 덮어쓰기 막기, 멈추기")
