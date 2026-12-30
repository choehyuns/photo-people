"""받을 사람별 전달 목록·용량 계산, 복사, 원본 대조. 원본은 읽기만 하고, 이미 있는 파일은 덮어쓰지 않는다."""
import collections, csv, hashlib, json, os, re, time

import numpy as np

from common import MAC, nfc, space

SPARE = 2 * 10**9   # 복사 뒤에도 남겨 둘 공간
BIG, BG_SIZE, BG_REL = .10, .06, .45   # 크게 나옴: 얼굴 높이가 사진 짧은 변의 10% 이상 / 배경: 6% 미만이면서 가장 큰 얼굴의 45% 미만
MODES = dict(all="나온 사진 전부", rep="연사는 대표만", big="얼굴이 크게 나온 사진만")
_g, _size = {}, {}


def bursts(P, c, idx):
    """연사 묶음. 사진 → (묶음, 점수, 대표인지). 이미 골라 둔 기록(pick)이 있으면 그것을, 없으면 직접 묶는다."""
    n = c.execute("select count(*) from photo").fetchone()[0]
    if _g.get("key") != (P.id, n): _g.update(key=(P.id, n), v=picked(P) if P.pick and P.pick.is_dir() else series(c, idx))
    return _g["v"]


def picked(P):
    """wedding-pick 의 연사·겹침 묶음(읽기만). 표지·엔딩은 다른 섹션과 겹치는 추천용이라 뺀다."""
    out = {}
    for f in sorted(P.pick.glob("result_*.json")):
        if f.name.startswith("._") or f.stem in ("result_cover", "result_ending"): continue
        r = json.loads(f.read_text(encoding="utf8"))
        for i, g in enumerate(r["groups"]):
            for k in g["ids"]: out.setdefault(k, ((f.stem, i), r["info"].get(k, {}).get("score", 0), k == g["rep"]))
    return out


def series(c, idx):
    """같은 카메라로 3초 안에 이어 찍었고 거의 같은 사진을 한 묶음으로 본다(한 묶음은 6초까지). 찍은 시각이 없는 사진은 묶지 않는다.
    점수는 얼굴의 또렷함·정면 정도·검출 점수로 매긴다."""
    T, S = {}, {}
    for k, b in c.execute("select id,tiny from pic"): t = np.frombuffer(b, np.uint8).astype(np.float32); T[k] = (t - t.mean()) / (t.std() + 1e-6)
    for k, s in c.execute("select photo,avg(min(1,sharp*15)*(1-min(1,abs(yaw)))*det) from face where px>=40 group by photo"): S[k] = s
    out, last, n = {}, {}, 0
    for k in sorted((k for k in idx if k in T), key=lambda k: (idx[k]["t"], idx[k]["path"])):
        m = idx[k]; g = last.get(m["cam"]) if m.get("real", True) else None
        if g and m["t"] - g[1] <= 3 and m["t"] - g[2] <= 6 and (m["w"] > m["h"]) == g[4] and float(T[k] @ T[g[3]]) / len(T[k]) >= .85: g[1], g[3] = m["t"], k
        else: n += 1; g = [n, m["t"], m["t"], k, m["w"] > m["h"]]; last[m["cam"]] = g
        out[k] = (g[0], S.get(k, 0), False)
    return out


def size(P, idx, k):
    if (P.id, k) not in _size: _size[P.id, k] = os.stat(P.path(idx, k)).st_size
    return _size[P.id, k]


def safe(name, used):
    """맥·윈도우에서 모두 쓸 수 있는 폴더 이름. 한글 자모는 합치고, 콜론 같은 글자는 바꾸고, 겹치면 번호를 붙인다."""
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", nfc(name)).strip().strip(".").strip()[:60].rstrip(". ") or "이름 없음"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", n): n += "_"
    base, i = n, 2
    while n.casefold() in used: n = f"{base}_{i}"; i += 1
    used.add(n.casefold()); return n


def choose(P, c, idx, pids, mode):
    """한 폴더의 사진 목록. 연사에서는 대표를 고르되, 대표에 없는 사람이 있으면 그 사람이 나온 컷을 더한다."""
    base, _, no = mode.partition("-"); at = collections.defaultdict(dict)
    if not pids: return [], {}
    for p, k, b, top in c.execute(f"select a.pid,f.photo,f.big,(select max(g.big) from face g where g.photo=f.photo) from asg a join face f on f.id=a.face where a.st in ('auto','user') and a.pid in ({','.join('?' * len(pids))})", pids):
        if k not in idx or idx[k].get("gone"): continue
        o = at[k].get(p); at[k][p] = max(o or (0, 0), (b, b / top))
    small = {k for k, v in at.items() if all(b < BG_SIZE and r < BG_REL for b, r in v.values())}; large = {k for k, v in at.items() if any(b >= BIG for b, _ in v.values())}
    pool = [k for k in at if not (no and k in small)]; g = collections.defaultdict(list); B = bursts(P, c, idx)
    for k in pool: g[B[k][0] if k in B else k].append(k)
    rep = []
    for L in g.values():
        want = {p for k in L for p in at[k]}; L = sorted(L, key=lambda k: (k not in small, B[k][2] if k in B else True, B[k][1] if k in B else 0), reverse=True)
        while want:   # 남은 사람이 가장 많이 나온 컷부터. 같으면 배경이 아닌 것, 원래 대표, 점수 높은 순서
            k = max(L, key=lambda k: len(want & at[k].keys())); rep.append(k); want -= at[k].keys()
    sets = dict(all=pool, rep=rep, big=[k for k in pool if k in large]); order = lambda L: sorted(L, key=lambda k: (idx[k]["t"], k))
    return order(sets[base]), dict(counts={m: len(v) for m, v in sets.items()}, small=small, bg=len(small))


def names(idx, L):
    """폴더 안에서 쓸 파일 이름. 다른 하위 폴더에 같은 이름이 있으면 번호를 붙인다."""
    used, out = set(), {}
    for k in L:
        a, e = os.path.splitext(nfc(os.path.basename(idx[k]["path"]))); n, i = a + e, 2
        while n.casefold() in used: n = f"{a}_{i}{e}"; i += 1
        used.add(n.casefold()); out[k] = n
    return out


def plan(P, c, idx):
    """폴더별 장수·용량 표와, 화면에서 확정한 것과 같은 목록인지 확인할 표시(token)."""
    free, unit = space(P.dest.parent); F, used = [], set()
    for r in c.execute("select * from rcpt order by id").fetchall():
        pids = [p for p in json.loads(r["pids"]) if c.execute("select 1 from person where id=?", (p,)).fetchone()]; L, x = choose(P, c, idx, pids, r["mode"])
        F.append(dict(id=r["id"], name=r["name"], dir=safe(r["name"], used), people=len(pids), mode=r["mode"], photos=L, names=names(idx, L), counts=x.get("counts", {}), bg=x.get("bg", 0), bg_in=[k for k in L if k in x["small"]] if L else [], bytes=sum(size(P, idx, k) for k in L), disk=sum(-(-size(P, idx, k) // unit) * unit for k in L)))
    U = {k for f in F for k in f["photos"]}; disk = sum(f["disk"] for f in F)
    return dict(folders=F, copies=sum(len(f["photos"]) for f in F), unique=len(U), bytes=sum(f["bytes"] for f in F), disk=disk, free=free, fits=free > disk + SPARE,
                dest=target(P.dest).name, token=hashlib.sha256(json.dumps([[f["dir"], f["photos"]] for f in F], ensure_ascii=False).encode()).hexdigest()[:24])


def digest(path):
    """복사본을 다시 읽어 확인값을 구한다. 맥에서는 캐시를 거치지 않고 디스크에서 읽는다."""
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as f:
        if MAC:
            import fcntl
            fcntl.fcntl(f, fcntl.F_NOCACHE, 1)
        while b := f.read(1 << 20): h.update(b)
    return h.hexdigest()


def real(d): return {n for n in os.listdir(d) if not n.startswith("._")}


def tidy(root):
    """맥이 외장 디스크에 만드는 '._' 짝 파일은 받는 분에게 필요 없다. 방금 만든 폴더 안에서만 지운다.
    exFAT 에서는 목록에 자모가 풀린 이름으로 나와도 합친 이름으로 지워야 한다."""
    for d, _, names in os.walk(root):
        for n in names:
            if n.startswith("._"):
                for x in {nfc(n), n}:
                    try: os.remove(os.path.join(nfc(d), x)); break
                    except FileNotFoundError: pass


def target(parent):
    """이미 있는 전달 폴더에는 쓰지 않고 새 번호를 붙인다."""
    d, i = parent, 2
    while d.exists(): d = parent.with_name(f"{parent.name}_{i}"); i += 1
    return d


def copy(J, P, idx, root, on=lambda n, b: None, stop=lambda: False):
    """복사하면서 원본 확인값을 구하고, 복사본을 디스크에서 다시 읽어 맞춘다. 문제가 있으면 멈추고 알린다."""
    root.mkdir(); done = 0; amount = 0; sums = {}; rows = []; before = {k: ((st := os.stat(J.path(idx, k))).st_size, st.st_mtime_ns) for f in P["folders"] for k in f["photos"]}
    for f in P["folders"]:
        if not f["photos"]: continue
        d = root / f["dir"]; d.mkdir(); bg = set(f["bg_in"])
        for k in f["photos"]:
            if stop(): raise InterruptedError("복사를 멈췄습니다. 만들던 폴더는 지우지 않고 남겨 두었습니다")
            src = J.path(idx, k); name = f["names"][k]; out, part = d / name, d / (name + ".part"); h = hashlib.sha256()
            if out.exists(): raise FileExistsError(f"같은 이름이 이미 있습니다: {f['dir']}/{name}")
            with open(src, "rb") as a, open(part, "xb") as b:
                while x := a.read(1 << 20): h.update(x); b.write(x)
                b.flush(); os.fsync(b.fileno())
            s = h.hexdigest()
            if sums.setdefault(k, s) != s or digest(part) != s: raise OSError(f"복사본이 원본과 다릅니다: {f['dir']}/{name}")
            os.utime(part, ns=(before[k][1], before[k][1])); os.rename(part, out); done += 1; amount += before[k][0]; on(done, amount)
            rows.append([f["dir"], name, idx[k]["folder"], idx[k]["shot"], "배경에 작게" if k in bg else "", before[k][0], s])
    def sheet(name, head, body):
        with open(root / name, "x", encoding="utf-8-sig", newline="") as o: w = csv.writer(o); w.writerow(head); w.writerows([["'" + v if isinstance(v, str) and v[:1] in "=+-@" and v else v for v in r] for r in body])
    label = lambda m: MODES[m.split("-")[0]] + (", 배경 제외" if m.endswith("-nobg") else "")
    sheet("전달_요약.csv", ["폴더", "사람 수", "사진 장수", "그중 배경에 작게", "용량(MB)", "전달 범위"], [[f["dir"], f["people"], len(f["photos"]), len(f["bg_in"]), round(f["bytes"] / 1e6, 1), label(f["mode"])] for f in P["folders"]])
    sheet("전달_목록.csv", ["폴더", "파일명", "원본 폴더", "찍은 시각", "표시", "크기(바이트)", "SHA-256"], rows)
    tidy(root)
    return check(J, P, idx, root, sums, before)


def check(J, P, idx, root, sums, before):
    """빠진 사진, 남는 사진, 한 폴더 안의 중복, 원본이 그대로인지 확인한다."""
    bad, note = [], []; n = 0
    for f in P["folders"]:
        if not f["photos"]: continue
        want = {n: k for k, n in f["names"].items()}; have = {nfc(x) for x in real(root / f["dir"])}; n += len(have)
        if len(want) != len(f["photos"]): bad.append(f"{f['dir']}: 목록에 같은 파일 이름")
        if want.keys() - have: bad.append(f"{f['dir']}: 빠진 사진 {len(want.keys() - have)}장")
        if have - want.keys(): bad.append(f"{f['dir']}: 목록에 없는 파일 {len(have - want.keys())}개")
        twice = [x for x, m in collections.Counter(sums[k] for k in f["photos"]).items() if m > 1]
        if twice: note.append(f"{f['dir']}: 원본에 내용이 똑같은 사진이 {len(twice)}쌍 있어 함께 들어갔습니다")
        for x in have & want.keys():
            if os.stat(root / f["dir"] / x).st_size != before[want[x]][0]: bad.append(f"{f['dir']}/{x}: 크기가 다름")
    for k, v in before.items():
        s = os.stat(J.path(idx, k))
        if (s.st_size, s.st_mtime_ns) != v: bad.append(f"원본이 바뀜: {k}")
    return dict(files=n, folders=sum(bool(f["photos"]) for f in P["folders"]), bad=bad, note=note)
