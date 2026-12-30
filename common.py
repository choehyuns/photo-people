"""사진 묶음(프로젝트)과 저장소. 원본 폴더는 읽기만 한다. 기록은 프로젝트마다 work/<번호>/ 안에 따로 둔다."""
import datetime, hashlib, io, json, os, pathlib, re, shutil, sqlite3, subprocess, sys, tempfile, threading, unicodedata

HERE = pathlib.Path(__file__).resolve().parent
WORK = HERE / "work"
KINDS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".tif", ".tiff"}
nfc = lambda s: unicodedata.normalize("NFC", s)
LOCK = threading.RLock()
MAC, WINDOWS = sys.platform == "darwin", sys.platform == "win32"
for _s in (sys.stdout, sys.stderr):   # 윈도우 명령 창에서도 한글이 깨지지 않게 한다
    if hasattr(_s, "reconfigure"): _s.reconfigure(encoding="utf8", errors="replace")

SCHEMA = """
create table if not exists photo(id text primary key, n integer);
create table if not exists pic(id text primary key, thumb blob, tiny blob);
create table if not exists face(id integer primary key, photo text, x real, y real, w real, h real, px integer,
  det real, yaw real, sharp real, norm real, big real, emb blob, emb2 blob, jpg blob);
create index if not exists face_photo on face(photo);
create table if not exists person(id integer primary key autoincrement, name text not null default '', hidden integer not null default 0);
create table if not exists asg(face integer primary key, pid integer, st text not null, sugg integer, score real);
create index if not exists asg_pid on asg(pid);
create table if not exists nope(face integer, pid integer, primary key(face,pid));
create table if not exists diff(a integer, b integer, primary key(a,b));
create table if not exists rcpt(id integer primary key autoincrement, name text not null, pids text not null, mode text not null default 'rep');
create table if not exists log(id integer primary key, ts text default (datetime('now','localtime')), label text, before text, undone integer not null default 0);
"""
# asg.st: auto 자동 / user 사람이 확정 / check 확인 필요 / out 분류 안 함. photo.n: 얼굴 수, 열 수 없으면 -1


def save_json(path, data):
    """임시 파일에 다 쓴 뒤 바꿔치기해서, 도중에 꺼져도 이전 내용이 남는다."""
    t = path.with_name(path.name + ".tmp")
    with open(t, "w", encoding="utf8") as f: json.dump(data, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(t, path)


class Project:
    """사진 폴더 하나. pick 은 wedding-pick 처럼 연사 묶음·미리보기를 이미 만들어 둔 폴더(없어도 된다)."""
    def __init__(self, folder):
        self.dir = pathlib.Path(folder); m = json.loads((self.dir / "project.json").read_text(encoding="utf8"))
        self.id, self.name, self.src, self.dest = self.dir.name, m["name"], pathlib.Path(m["src"]), pathlib.Path(m["dest"]); self.pick = pathlib.Path(m["pick"]) if m.get("pick") else None

    def connect(self):
        c = sqlite3.connect(self.dir / "people.db", check_same_thread=False, isolation_level=None); c.row_factory = sqlite3.Row; c.executescript(SCHEMA); c.execute("pragma synchronous=full"); return c

    def index(self):
        f = self.dir / "index.json"; return json.loads(f.read_text(encoding="utf8")) if f.exists() else {}

    def path(self, idx, k): return self.src / idx[k]["path"]

    def scan(self, on=lambda n: None):
        """사진 목록을 새로 훑는다. 있던 사진의 번호는 그대로 두고, 새 사진은 더하고, 없어진 사진은 표시만 한다."""
        if not self.src.is_dir(): raise FileNotFoundError(f"사진 폴더가 없습니다. 외장 디스크를 확인해 주세요: {self.src}")
        idx = self.index(); had = {nfc(m["path"]): k for k, m in idx.items()}; seen, new, odd = set(), [], []
        for d, ds, fs in os.walk(self.src):
            ds[:] = sorted(x for x in ds if not x.startswith(".") and not x.endswith((".photoslibrary", ".app")) and pathlib.Path(d, x) != self.dest and not nfc(x).startswith(nfc(self.dest.name)))
            for n in sorted(fs):
                if n.startswith(".") or os.path.splitext(n)[1].lower() not in KINDS: continue
                p = pathlib.Path(os.path.relpath(os.path.join(d, n), self.src)).as_posix(); k = had.get(nfc(p))
                if k is None: k = "f" + hashlib.sha1(nfc(p).encode()).hexdigest()[:14]; new.append((k, p))
                seen.add(k)
        for i, (k, p) in enumerate(new):
            idx[k] = facts(self.src / p, p)
            if i % 100 == 0: on(i)
        for k, m in idx.items():
            if k in seen: m.pop("gone", None)
            else: m["gone"] = True
        save_json(self.dir / "index.json", idx); return idx


def facts(full, rel):
    """찍은 시각과 카메라. 기록이 없는 사진은 파일 시각을 쓰고 표시해 둔다."""
    from PIL import Image
    heif(); t = cam = None; w = h = 0
    try:
        with Image.open(full) as im:
            e = im.getexif(); x = e.get_ifd(0x8769); cam = str(e.get(272) or ""); w, h = im.size; w, h = (h, w) if e.get(274) in (5, 6, 7, 8) else (w, h); s = x.get(36867) or e.get(306)
            if s: t = datetime.datetime.strptime(str(s)[:19], "%Y:%m:%d %H:%M:%S").timestamp() + float("0." + (re.sub(r"\D", "", str(x.get(37521) or "")) or "0"))
    except Exception:
        if MAC and full.suffix.lower() in (".heic", ".heif"):   # PIL 이 못 여는 아이폰 사진은 맥의 sips 로 읽는다
            o = subprocess.run(["sips", "-g", "creation", "-g", "model", "-g", "pixelWidth", "-g", "pixelHeight", str(full)], capture_output=True, text=True).stdout; g = dict(re.findall(r"^\s+(\w+): (.+)$", o, re.M)); cam = g.get("model", ""); cam = "" if cam == "<nil>" else cam
            try: w, h = int(g.get("pixelWidth", 0)), int(g.get("pixelHeight", 0)); t = datetime.datetime.strptime(g.get("creation", ""), "%Y:%m:%d %H:%M:%S").timestamp()
            except ValueError: pass
    real = t is not None; t = t if real else os.stat(full).st_mtime; when = datetime.datetime.fromtimestamp(t)
    return dict(path=rel, folder=nfc(os.path.dirname(rel)) or "(맨 위 폴더)", cam=cam or "", t=t, real=real, shot=when.strftime("%Y-%m-%d %H:%M:%S"), w=w, h=h)


def projects():
    out = []
    for f in sorted(WORK.glob("p*/project.json"), key=lambda f: int(re.sub(r"\D", "", f.parent.name) or 0)): out.append(Project(f.parent))
    return out


def add_project(src, name=None, pick=None, dest=None):
    src = pathlib.Path(os.path.expanduser(str(src).strip())).resolve()
    if not src.is_dir(): raise ValueError("그런 폴더가 없습니다. 경로를 확인해 주세요")
    if src == pathlib.Path(src.anchor) or src == pathlib.Path.home() or HERE == src or HERE in src.parents or src in HERE.parents: raise ValueError("이 폴더는 너무 넓거나 도구가 들어 있는 폴더입니다. 사진이 든 폴더를 골라 주세요")
    for p in projects():
        if nfc(str(p.src)) == nfc(str(src)): return p
    WORK.mkdir(exist_ok=True); n = max([int(re.sub(r"\D", "", d.name) or 0) for d in WORK.glob("p*") if d.is_dir()] + [0]) + 1; d = WORK / f"p{n}"; d.mkdir(); nm = nfc(name or src.name)
    save_json(d / "project.json", dict(name=nm, src=str(src), dest=str(dest or src.parent / f"{nfc(src.name)}_인물별"), **({"pick": str(pick)} if pick else {}))); return Project(d)


def heif():
    """윈도우에서 아이폰 사진(HEIC)을 PIL 로 열 수 있게 한다. 맥은 내장 sips 를 쓴다."""
    if not MAC:
        import pillow_heif
        pillow_heif.register_heif_opener()


def image_bytes(path):
    """OpenCV 가 읽을 수 있는 내용. HEIC 는 잠깐 JPEG 으로 바꾼다(원본은 그대로)."""
    path = pathlib.Path(path)
    if path.suffix.lower() not in (".heic", ".heif"): return path.read_bytes()
    if not MAC:
        from PIL import Image, ImageOps
        heif(); o = io.BytesIO()
        with Image.open(path) as im: ImageOps.exif_transpose(im).convert("RGB").save(o, "JPEG", quality=95)
        return o.getvalue()
    with tempfile.TemporaryDirectory() as d:
        o = os.path.join(d, "a.jpg"); r = subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "95", str(path), "--out", o], capture_output=True)
        if r.returncode or not os.path.exists(o): raise ValueError("열 수 없는 사진")
        return pathlib.Path(o).read_bytes()


def space(folder):
    """남은 공간과, 파일 하나가 차지하는 최소 단위(바이트)."""
    free = shutil.disk_usage(folder).free
    if not WINDOWS: return free, os.statvfs(folder).f_frsize
    import ctypes
    a, b, x, y = (ctypes.c_ulong() for _ in range(4)); root = os.path.splitdrive(os.path.abspath(folder))[0] + "\\"
    return free, (a.value * b.value if ctypes.windll.kernel32.GetDiskFreeSpaceW(ctypes.c_wchar_p(root), *map(ctypes.byref, (a, b, x, y))) else 0) or 4096
