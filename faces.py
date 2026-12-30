"""얼굴 찾기 → 눈·코·입으로 정렬 → 특징값. 인터넷을 쓰지 않는다."""
import os; os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
import multiprocessing, threading, time
from concurrent.futures import ProcessPoolExecutor

import cv2
import numpy as np
import onnxruntime as ort

from common import HERE, LOCK, MAC, image_bytes

cv2.setNumThreads(1)
TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)
TILE, LAP, BATCH, local, _s = 1536, 320, 16, threading.local(), {}


def session(name):
    if name not in _s:
        o = ort.SessionOptions(); o.log_severity_level = 3; o.intra_op_num_threads = 4 if MAC else max(2, (os.cpu_count() or 4) - 2)
        _s[name] = ort.InferenceSession(str(HERE / "models" / name), o, providers=(["CoreMLExecutionProvider"] if MAC and "glint" in name else []) + ["CPUExecutionProvider"])
    return _s[name]


def tiles(H, W):
    """전체를 1024·2048 로 줄인 것과, 원본 크기 조각들. 원본을 통째로 넣으면 메모리를 1GB 넘게 써서 나눠 본다."""
    for side in (1024, 2048): yield 0, 0, W, H, min(1, side / max(H, W))
    step = lambda n: sorted({min(i, max(0, n - TILE)) for i in range(0, n, TILE - LAP)})
    for y in step(H):
        for x in step(W): yield x, y, min(TILE, W - x), min(TILE, H - y), 1


def detect(im):
    """큰 얼굴은 줄인 사진에서, 단체 사진의 작은 얼굴은 원본 크기 조각에서 찾아 합친다."""
    H, W = im.shape[:2]; R = []
    if not hasattr(local, "yn"): local.yn = cv2.FaceDetectorYN.create("onnx", np.fromfile(HERE / "models/yunet.onnx", np.uint8), np.zeros(0, np.uint8), (320, 320), .6, .3, 5000)   # 윈도우의 OpenCV 는 한글 경로를 못 열어 내용을 넘긴다
    for x0, y0, w0, h0, k in tiles(H, W):
        a = im[y0:y0 + h0, x0:x0 + w0]; a = a if k == 1 else cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        local.yn.setInputSize((a.shape[1], a.shape[0])); r = local.yn.detect(np.ascontiguousarray(a))[1]
        if r is None: continue
        r = r.copy(); r[:, :14] *= w0 / a.shape[1]
        if (w0, h0) != (W, H):   # 조각 안쪽 경계에 걸려 잘린 얼굴은 버린다. 겹친 옆 조각이나 줄인 사진에서 온전히 잡힌다
            m = 4; ok = ((r[:, 0] > m) | (x0 == 0)) & ((r[:, 1] > m) | (y0 == 0)) & ((r[:, 0] + r[:, 2] < w0 - m) | (x0 + w0 >= W)) & ((r[:, 1] + r[:, 3] < h0 - m) | (y0 + h0 >= H)); r = r[ok]
        r[:, [0, 4, 6, 8, 10, 12]] += x0; r[:, [1, 5, 7, 9, 11, 13]] += y0; R.append(r)
    keep = []
    for f in sorted(np.concatenate(R), key=lambda f: -f[14]) if R else []:
        x, y, w, h = f[:4]
        def same(g):
            iw = min(x + w, g[0] + g[2]) - max(x, g[0]); ih = min(y + h, g[1] + g[3]) - max(y, g[1])
            i = max(0, iw) * max(0, ih); return i / (w * h + g[2] * g[3] - i) > .35 or i / min(w * h, g[2] * g[3]) > .7
        if min(w, h) >= 20 and not any(same(g) for g in keep): keep.append(f)
    return keep


def align(im, p):
    """눈·코·입을 표준 위치에 맞춘 112x112. 큰 얼굴은 먼저 줄여서 계단 무늬가 생기지 않게 한다."""
    M = cv2.estimateAffinePartial2D(p, TEMPLATE, method=cv2.LMEDS)[0]
    if M is None: return None
    s = float(np.hypot(M[0, 0], M[1, 0])); c = p.mean(0); r = int(90 / s) + 2
    x0, y0 = max(0, int(c[0]) - r), max(0, int(c[1]) - r); a = im[y0:int(c[1]) + r, x0:int(c[0]) + r]
    if min(a.shape[:2]) < 8: return None
    k = min(1, s * 2); b = cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else a
    q = (p - [x0, y0]) * [b.shape[1] / a.shape[1], b.shape[0] / a.shape[0]]
    M = cv2.estimateAffinePartial2D(q.astype(np.float32), TEMPLATE, method=cv2.LMEDS)[0]
    return None if M is None else cv2.warpAffine(b, M, (112, 112), flags=cv2.INTER_LINEAR)


def read(path):
    im = cv2.imdecode(np.frombuffer(image_bytes(path), np.uint8), cv2.IMREAD_COLOR)
    if im is None: raise ValueError(f"열 수 없는 사진: {path}")
    return im


def shrink(im, side):
    k = side / max(im.shape[:2]); return im if k >= 1 else cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


def jpg(im, q): return cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


def look(path):
    """사진 한 장: 얼굴들, 작은 그림, 연사 비교용 아주 작은 그림. 못 여는 사진은 None 을 돌려주고 나머지는 계속한다."""
    try: im = read(path)
    except (ValueError, OSError, cv2.error): return None
    t = shrink(im, 560); return look_in(im), jpg(t, 82), cv2.resize(t, (32, 32), interpolation=cv2.INTER_AREA).tobytes()


def look_in(im):
    H, W = im.shape[:2]; out = []
    for f in detect(im):
        x, y, w, h = map(float, f[:4]); p = f[4:14].reshape(5, 2).astype(np.float32); a = align(im, p)
        if a is None: continue
        e = p[1] - p[0]; d = float(np.hypot(*e)) + 1e-6; yaw = float(np.dot(p[2] - (p[0] + p[1]) / 2, e) / d / d)   # 코가 두 눈 가운데에서 벗어난 정도
        g = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)[20:104, 20:92].astype(np.float32); sharp = float(cv2.Laplacian(cv2.GaussianBlur(g, (3, 3), 0), cv2.CV_32F).var() / (g.var() + 25))
        s = int(1.7 * max(w, h)); t = cv2.getRectSubPix(im, (min(s, W), min(s, H)), (x + w / 2, y + h / 2)); k = 200 / max(t.shape[:2])
        t = cv2.resize(t, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
        out.append(dict(box=(x / W, y / H, w / W, h / H), px=int(h), det=float(f[14]), yaw=yaw, sharp=sharp, big=h / min(H, W), a=a, jpg=cv2.imencode(".jpg", t, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()))
    return out


def embed(A, sface=False):
    """특징값. 좌우를 뒤집은 얼굴과 합쳐 조금 더 안정되게 한다. 길이(norm)는 화질의 힌트가 된다."""
    X = np.stack(A)[..., ::-1].astype(np.float32).transpose(0, 3, 1, 2); X = X if sface else X / 127.5 - 1
    X = np.concatenate([X, X[..., ::-1]]); s = session("sface.onnx" if sface else "glintr100.onnx"); n = s.get_inputs()[0].name; b = 1 if sface else BATCH; out = []
    for i in range(0, len(X), b):
        x = X[i:i + b]; m = len(x)
        if m < b: x = np.concatenate([x, np.zeros((b - m, 3, 112, 112), np.float32)])
        out.append(s.run(None, {n: np.ascontiguousarray(x)})[0][:m])
    V = np.concatenate(out); V = V[:len(A)] + V[len(A):]; L = np.linalg.norm(V, axis=1)
    return (V / L[:, None]).astype(np.float32), L


def watch():
    """화면 프로그램이 꺼지면 얼굴 찾는 프로세스도 스스로 꺼진다."""
    me = multiprocessing.parent_process()
    def look_up():
        while me.is_alive(): time.sleep(2)
        os._exit(0)
    threading.Thread(target=look_up, daemon=True).start()


def analyze(c, src, idx, ids, both=True, on=lambda d, n: None, stop=lambda: False):
    """아직 안 한 사진만 처리하고 사진 묶음마다 저장한다. 꺼져도 이어서 한다."""
    have = {r[0] for r in c.execute("select id from photo")}; todo = [k for k in ids if k not in have]; n = len(ids); on(n - len(todo), n)
    if not todo: return
    # OpenCV 5 의 얼굴 찾기는 스레드로 나누면 빨라지지 않아 프로세스를 나눈다
    with ProcessPoolExecutor(max(1, min(6, (os.cpu_count() or 4) - 2)), multiprocessing.get_context("spawn"), initializer=watch) as ex:
        jobs, ahead = {}, 0
        for i in range(0, len(todo), 12):
            if stop(): ex.shutdown(cancel_futures=True); return
            while ahead < min(len(todo), i + 36): jobs[ahead] = ex.submit(look, src / idx[todo[ahead]]["path"]); ahead += 1   # 특징값을 계산하는 동안에도 다음 사진에서 얼굴을 찾는다
            part = todo[i:i + 12]; L = [jobs.pop(i + j).result() for j in range(len(part))]; F = [(k, f) for k, l in zip(part, L) if l for f in l[0]]
            if F:
                V, N = embed([f["a"] for _, f in F]); V2 = embed([f["a"] for _, f in F], True)[0] if both else None
            with LOCK:
                c.execute("begin")
                try:
                    for j, (k, f) in enumerate(F):
                        c.execute("insert into face(photo,x,y,w,h,px,det,yaw,sharp,norm,big,emb,emb2,jpg) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (k, *f["box"], f["px"], f["det"], f["yaw"], f["sharp"], float(N[j]), f["big"], V[j].tobytes(), V2[j].tobytes() if both else None, f["jpg"]))
                    c.executemany("insert into photo values(?,?)", [(k, len(l[0]) if l else -1) for k, l in zip(part, L)]); c.executemany("insert or replace into pic values(?,?,?)", [(k, l[1], l[2]) for k, l in zip(part, L) if l]); c.execute("commit")
                except BaseException: c.execute("rollback"); raise
            on(n - len(todo) + i + len(part), n)
