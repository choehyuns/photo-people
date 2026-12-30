"""인물 묶기. 섞는 것보다 나눠 두는 쪽으로 기울인다. 사람이 정한 것(user, nope, 이름)은 바꾸지 않는다."""
import numpy as np

from common import LOCK

JOIN, AUTO, GAP, HINT, CHUNK = .55, .62, .10, .50, 2500   # 묶음끼리 합침 / 묶음에 자동으로 넣음 / 2등과의 차이 / 추천만 함 / 한 번에 묶는 얼굴 수
MIN_DET, MIN_PX, MAX_YAW, MIN_NORM = .85, 60, .30, 0.   # 이보다 나쁜 얼굴은 묶음을 만드는 데 쓰지 않는다

CLEAR, FUSE = .01, .70   # 묶음 얼굴들의 또렷함 중앙값이 이보다 낮으면 '흐린 얼굴'으로 접어 둔다 / 또렷한 묶음끼리 중심이 이만큼 닮으면 합침


def load(c, where="1", args=()):
    R = c.execute(f"select f.id,f.photo,f.px,f.det,f.yaw,f.norm,f.emb,a.pid,a.st,f.emb2,f.sharp from face f left join asg a on a.face=f.id where {where} order by f.id", args).fetchall()
    return R, (np.stack([np.concatenate([np.frombuffer(r["emb"], np.float32), np.frombuffer(r["emb2"], np.float32)]) for r in R]) / np.sqrt(2) if R else np.zeros((0, 640), np.float32))


def link(S, n, photos, ban, fixed, thr):
    """평균 유사도가 thr 이상인 묶음을 가까운 것부터 합친다. S=특징값 합, n=얼굴 수. 같은 사진에 함께 있는 묶음끼리는 합치지 않는다."""
    m = len(n); S, n = S.astype(np.float64).copy(), np.asarray(n, float).copy(); D = S @ S.T   # 합끼리의 내적 / (수*수) = 평균 유사도
    no = np.zeros((m, m), bool); np.fill_diagonal(no, True); by = {}
    for i, p in enumerate(photos):
        for k in p: by.setdefault(k, []).append(i)
    for v in by.values(): no[np.ix_(v, v)] = True
    fx = np.where(fixed)[0]; no[np.ix_(fx, fx)] = True
    for i, j in ban: no[i, j] = no[j, i] = True
    A = D / np.outer(n, n); A[no] = -1; best, val = A.argmax(1), A.max(1); live, own = np.ones(m, bool), [[i] for i in range(m)]
    while m > 1:
        i = int(val.argmax())
        if val[i] < thr: break
        j = int(best[i])
        if fixed[j]: i, j = j, i
        own[i] += own[j]; own[j] = []; live[j] = False; n[i] += n[j]; fixed[i] = fixed[i] or fixed[j]
        D[i] += D[j]; D[:, i] = D[i]; no[i] |= no[j]; no[:, i] = no[i]; no[j] = no[:, j] = True
        A[j] = A[:, j] = -1; val[j] = -1; r = D[i] / (n[i] * n); r[no[i]] = -1; A[i] = A[:, i] = r
        best[i], val[i] = r.argmax(), r.max()
        up = r > val; up[i] = False; best[up], val[up] = i, r[up]
        for q in np.where(live & ((best == j) | (best == i)))[0]: best[q], val[q] = A[q].argmax(), A[q].max()
    return [o for o in own if o]


def fuse(items):
    """또렷한 묶음끼리 중심을 비교해 한 번 더 합친다. 흐린 얼굴은 서로 닮아 보여서 하지 않는다. items: [번호, 얼굴들, 합, 사진들, 또렷함, 아닌 사람들]"""
    while True:
        A = [x for x in items if x[4] >= CLEAR * 2]
        if len(A) < 2: return items
        M = np.stack([x[2] / (np.linalg.norm(x[2]) + 1e-9) for x in A]); X = np.triu(M @ M.T, 1); I, J = np.where(X >= FUSE); used = set(); gone = set()
        for q in np.argsort(-X[I, J]):
            i, j = int(I[q]), int(J[q]); a, b = A[i], A[j]
            if i in used or j in used or a[3] & b[3] or (a[0] and b[0]) or a[0] in b[5] or b[0] in a[5]: continue
            if b[0]: a, b = b, a
            a[1] += b[1]; a[2] = a[2] + b[2]; a[3] = a[3] | b[3]; a[4] = min(a[4], b[4]); a[5] = a[5] | b[5]; used |= {i, j}; gone.add(id(b))
        if not gone: return items
        items = [x for x in items if id(x) not in gone]


def clear(c):
    """사람별 또렷함(얼굴들의 중앙값)."""
    d = {}
    for p, v in c.execute("select a.pid,f.sharp from asg a join face f on f.id=a.face where a.pid is not null"): d.setdefault(p, []).append(v)
    return {p: float(np.median(v)) for p, v in d.items()}


def good(r): return r["det"] >= MIN_DET and r["px"] >= MIN_PX and abs(r["yaw"]) <= MAX_YAW and r["norm"] >= MIN_NORM


def centers(c):
    """사람별 특징값 평균. 사람이 확정했거나 자동으로 넣은 얼굴만 쓴다."""
    R, V = load(c, "a.st in ('auto','user') and a.pid is not null"); out = {}
    for r, v in zip(R, V): x = out.setdefault(r["pid"], [np.zeros(V.shape[1]), 0, set()]); w = 1 if good(r) or r["st"] == "user" else .3; x[0] += v * w; x[1] += w; x[2].add(r["photo"])
    return out


def rank(v, photo, C, no=()):
    """얼굴 하나에 가까운 사람 순서. 같은 사진에 이미 있는 사람과, 아니라고 답한 사람은 뺀다."""
    return sorted(((float(v @ x[0]) / (np.linalg.norm(x[0]) + 1e-9), p) for p, x in C.items() if photo not in x[2] and p not in no), reverse=True)


def run(c, idx):
    """새 얼굴을 기존 사람에게 붙이거나 새 묶음으로 만든다. 확인 필요로 남은 얼굴은 다시 본다."""
    with LOCK:
        c.execute("begin")
        try: r = _run(c, idx); c.execute("commit"); return r
        except BaseException: c.execute("rollback"); raise


def _run(c, idx):
    R, V = load(c, "a.face is null or a.st='check'"); nope = {}
    for f, p in c.execute("select face,pid from nope"): nope.setdefault(f, set()).add(p)
    order = sorted(range(len(R)), key=lambda i: idx[R[i]["photo"]]["t"]); G = [i for i in order if good(R[i]) and R[i]["st"] is None]; groups = []
    for a in range(0, len(G), CHUNK):
        g = G[a:a + CHUNK]; groups += [[g[x] for x in o] for o in link(V[g], [1] * len(g), [{R[i]["photo"]} for i in g], [], np.zeros(len(g), bool), JOIN)]
    C = centers(c); P = list(C); k = len(P)
    S = np.array([C[p][0] for p in P] + [V[g].sum(0) for g in groups]).reshape(-1, 640); n = [C[p][1] for p in P] + [len(g) for g in groups]
    if k or len(G) > CHUNK:
        groups_in = [None] * k + groups; at = {p: i for i, p in enumerate(P)}
        ban = [(k + j, at[p]) for j, g in enumerate(groups) for i in g for p in nope.get(R[i]["id"], ()) if p in at]
        done = link(S, n, [C[p][2] for p in P] + [{R[i]["photo"] for i in g} for g in groups], ban, np.arange(len(n)) < k, JOIN)
        groups = [(P[min(o)] if min(o) < k else None, [i for x in o if x >= k for i in groups_in[x]]) for o in done]
    else: groups = [(None, g) for g in groups]
    sharp, had = clear(c), {p for p, _ in groups if p}; items = []
    for p, g in groups: items.append([p, list(g), (C[p][0] if p else 0) + V[g].sum(0), (C[p][2] if p else set()) | {R[i]["photo"] for i in g}, sharp[p] if p else float(np.median([R[i]["sharp"] for i in g])), {x for i in g for x in nope.get(R[i]["id"], ())}])
    items += [[p, [], C[p][0], C[p][2], sharp[p], set()] for p in C if p not in had]
    groups = [(x[0], x[1]) for x in fuse(items) if x[1]]
    left = {i for i in range(len(R))}
    def put(i, pid, st, sugg, score): c.execute("insert or replace into asg values(?,?,?,?,?)", (R[i]["id"], pid, st, sugg, score)); left.discard(i)
    lone = []
    for pid, g in groups:
        if pid is None and len(g) == 1: lone.append(g[0]); continue
        if pid is None: pid = c.execute("insert into person(name) values('')").lastrowid
        for i in g: put(i, pid, "auto", None, None)
    C = centers(c); alone = set(lone); P = list(C); at = {p: i for i, p in enumerate(P)}; best = []
    if P and left:
        M = np.stack([C[p][0] / (np.linalg.norm(C[p][0]) + 1e-9) for p in P]); here = {}
        for p in P:
            for k in C[p][2]: here.setdefault(k, []).append(at[p])
        X = M @ M.T; twin = X >= JOIN   # 아직 합치지 않은 같은 사람일 수 있는 묶음. 이런 묶음끼리 비슷한 것은 애매한 것으로 보지 않는다
        for v in here.values(): twin[np.ix_(v, v)] = False
        for i in left:
            v = M @ V[i]; v[here.get(R[i]["photo"], [])] = -1; v[[at[p] for p in nope.get(R[i]["id"], ()) if p in at]] = -1
            j = int(v.argmax()); o = v.copy(); o[j] = -1; o[twin[j]] = -1; best.append((float(v[j]), float(v[j] - o.max()), i, P[j]))
    else: best = [(0., 0., i, None) for i in left]
    for s, gap, i, p in sorted(best, key=lambda x: -x[0]):
        r = R[i]; mine = r["id"] in nope   # 사람이 한 번 아니라고 한 얼굴은 자동으로 넣지 않는다
        if p and s >= AUTO and gap >= GAP and not mine and r["det"] >= .7 and r["photo"] not in C[p][2]: put(i, p, "auto", None, s); C[p][2].add(r["photo"])
        elif p and s >= HINT: put(i, None, "check", p, s)
        elif i in alone and r["st"] is None: q = c.execute("insert into person(name) values('')").lastrowid; put(i, q, "auto", None, None)
        else: put(i, None, "check", None, s)
    c.execute("update log set undone=1")   # 새 얼굴이 섞인 뒤에는 그 이전으로 되돌리지 않는다
    return len(R)


def lookalikes(c, first=(), limit=60, low=.50):
    """같은 사람일 수 있는 묶음 쌍. 같은 사진에 함께 나온 적이 없고, 사람이 '다른 사람'이라고 답하지 않은 것만.
    흐린 묶음은 누구와도 닮아 보이므로, 둘 다 또렷한 쌍만 묻는다. 이름·폴더가 있는 사람은 조금 흐려도 묻는다."""
    C, q = centers(c), clear(c); no = {tuple(r) for r in c.execute("select a,b from diff")}; P = [p for p in C if q[p] >= CLEAR * (.4 if p in first else 1)]
    if len(P) < 2: return []
    M = np.stack([C[p][0] / (np.linalg.norm(C[p][0]) + 1e-9) for p in P]); X = np.triu(M @ M.T, 1); I, J = np.where(X >= low)
    out = [(float(X[i, j]), P[i], P[j]) for i, j in zip(I, J) if not C[P[i]][2] & C[P[j]][2] and (min(P[i], P[j]), max(P[i], P[j])) not in no]
    return sorted(out, key=lambda x: (x[1] in first or x[2] in first, x[0]), reverse=True)[:limit]


def near(c, pids, person):
    """받을 사람(또는 폴더)을 골랐을 때 먼저 보여 줄 묶음.
    close: 고른 사람과 닮았고 함께 나온 사진이 거의 없는 묶음(옆모습 등으로 나뉜 같은 사람일 수 있다).
    along: 폴더일 때만, 적은 인원이 찍힌 사진에 함께 자주 나온 묶음(가족·일행일 수 있다)."""
    C = centers(c); P = [p for p in C if p not in pids]; T = [p for p in pids if p in C]
    if not P or not T: return dict(close=[], along=[])
    no = {tuple(r) for r in c.execute("select a,b from diff")}; u = lambda p: C[p][0] / (np.linalg.norm(C[p][0]) + 1e-9); S = np.stack([u(p) for p in P]) @ np.stack([u(p) for p in T]).T; close = []
    for i, p in enumerate(P):
        ok = [float(S[i, j]) for j, t in enumerate(T) if S[i, j] >= .40 and (min(p, t), max(p, t)) not in no and len(C[p][2] & C[t][2]) <= .05 * min(len(C[p][2]), len(C[t][2]))]
        if ok: close.append((max(ok), p))
    close = [p for _, p in sorted(close, reverse=True)[:24]]; along = []
    if not person:
        n = {}
        for x in C.values():
            for k in x[2]: n[k] = n.get(k, 0) + 1
        here = set().union(*(C[t][2] for t in T)); W = {p: sum(1 / n[k] for k in C[p][2] & here) for p in P if p not in close}; along = [p for p in sorted(W, key=W.get, reverse=True)[:24] if W[p] >= .5]
    return dict(close=close, along=along)


def reset(c, idx):
    """이름·묶음·폴더·답변을 지우고 새로 묶는다. 찾아 둔 얼굴은 그대로 쓴다. 백업은 부르는 쪽에서 한다."""
    with LOCK:
        c.execute("begin")
        for t in ("asg", "person", "nope", "diff", "rcpt", "log"): c.execute(f"delete from {t}")
        c.execute("commit"); run(c, idx); run(c, idx)   # 두 번째에는 늘어난 묶음을 기준으로 남은 얼굴을 다시 맞춘다
