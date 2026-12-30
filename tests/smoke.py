"""사진 폴더 열기부터 복사까지 한 번 돌려 본다. 공개된 인물 사진(NASA, scikit-image 에 들어 있음)을 늘려서 쓴다.
실행: env/bin/python -B tests/smoke.py     setup.py 를 먼저 돌리고, scikit-image 가 필요하다"""
import json, os, pathlib, shutil, subprocess, sys, tempfile, time, traceback, urllib.request

from PIL import Image, ImageEnhance
from skimage import data

REPO = pathlib.Path(__file__).resolve().parent.parent
WINDOWS = sys.platform == "win32"; COLON = "" if WINDOWS else ":"   # 윈도우 폴더 이름에는 콜론을 못 쓴다
for stream in (sys.stdout, sys.stderr): stream.reconfigure(encoding="utf8")
SKIP = shutil.ignore_patterns("work", "env", ".git", "models", "__pycache__", "._*")


def heic(f):
    """맥은 sips, 윈도우는 pillow-heif 로 만든다."""
    if WINDOWS:
        import pillow_heif
        with Image.open(f) as im: pillow_heif.from_pillow(im).save(f.with_suffix(".heic"), quality=90)
    else: subprocess.run(["sips", "-s", "format", "heic", str(f), "--out", str(f.with_suffix(".heic"))], capture_output=True, check=True)
    f.unlink()


def photos(folder):
    """사진 13장: 하위 폴더 둘에 같은 파일 이름, 옆으로 누운 사진, PNG, HEIC, 열 수 없는 사진."""
    face = Image.fromarray(data.astronaut()).resize((2000, 2000), Image.Resampling.LANCZOS)
    for i in range(12):
        d = folder / (f"첫날{COLON} 낮" if i < 6 else "둘째 날"); d.mkdir(parents=True, exist_ok=True); s = i // 3 * 40; im = ImageEnhance.Brightness(face.crop((s, 0, 1500 + s, 2000))).enhance(.85 + i % 4 * .1); e = Image.Exif()
        e[272] = "Camera"; e.get_ifd(0x8769)[36867] = f"2026:01:01 12:{i // 3:02}:{i % 3:02}"
        if i == 4: im = im.rotate(90, expand=True); e[274] = 6
        im.save(d / f"IMG_{i % 6}.{'png' if i == 5 else 'jpg'}", exif=e, **({} if i == 5 else dict(quality=90)))
    h = folder / "둘째 날/IMG_5.jpg"; heic(h)
    (folder / "깨진 사진.jpg").write_bytes(b"no"); (folder / "._IMG_0.jpg").write_bytes(b"skip")


def main():
    root = pathlib.Path(tempfile.mkdtemp(prefix="photo-people-smoke-")).resolve(); tool, src = root / "도구", root / f"행사{COLON} 사진, 모음"; shutil.copytree(REPO, tool, ignore=SKIP); shutil.copytree(REPO / "models", tool / "models") if WINDOWS else (tool / "models").symlink_to(REPO / "models"); photos(src)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in src.rglob("*") if p.is_file()}; log = open(root / "log.txt", "w", encoding="utf8"); server = subprocess.Popen([sys.executable, "-B", "server.py", "8797"], cwd=tool, stdout=log, stderr=log)
    try:
        url = tool / "work/url.txt"
        for _ in range(60):
            if url.exists() and url.read_text(): break
            time.sleep(.5)
        site = url.read_text(); raw = lambda page, sent=None: urllib.request.urlopen(site + page, json.dumps(sent).encode() if sent else None, timeout=60).read(); ask = lambda *a: json.loads(raw(*a))
        for _ in range(20):
            try: ask("state"); break
            except OSError: time.sleep(.5)
        def do(**b): r = ask("act", b); assert not r.get("error"), (b, r); return r
        def rest(key):
            while (s := ask("state"))[key]["on"]: assert server.poll() is None, "서버가 꺼짐"; time.sleep(.5)
            return s
        do(do="add", path=str(src)); s = rest("job"); assert s["all"] == 13, s["all"]
        do(do="runall"); s = rest("job"); assert not s["job"]["error"], s["job"]; top = max(s["persons"], key=lambda p: p["photos"])
        assert s["seen"] == 13 and s["broken"] == 1 and top["photos"] == 12, (s["seen"], s["broken"], [p["photos"] for p in s["persons"]])
        assert raw(f"face/p1/{top['cover']}")[:2] == b"\xff\xd8"; k = ask(f"person/{top['id']}")["faces"][-1]["photo"]; assert raw(f"photo/p1/{k}")[:2] == raw(f"thumb/p1/{k}")[:2] == b"\xff\xd8"
        do(do="name", pid=top["id"], name="우주인"); do(do="folder", name="우주인: 전달", pids=[top["id"]]); plan = ask("plan"); f = plan["folders"][0]
        assert f["counts"]["all"] == 12 and 4 <= f["counts"]["rep"] < 12, f["counts"]
        do(do="mode", id=f["id"], mode="all"); do(do="copy", token=ask("plan")["token"]); s = rest("out"); assert "모두 원본과 같고" in s["out"]["msg"] and not s["out"]["bad"], s["out"]
        out = sorted(p.name for p in (root / f"행사{COLON} 사진, 모음_인물별/우주인_ 전달").iterdir()); assert len(out) == 12 and "IMG_0_2.jpg" in out, out
        assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in src.rglob("*") if p.is_file()}, "원본이 바뀜"
        print("통과: 폴더 열기, 분석, 이름, 전달, 원본 그대로")
    finally:
        server.terminate(); server.wait(20); log.close(); print("\n".join(x for x in (root / "log.txt").read_text(encoding="utf8", errors="replace").splitlines() if "net_impl" not in x)[-3000:]); shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    try: main()
    except BaseException:
        if os.environ.get("GITHUB_ACTIONS"): print("::error::" + traceback.format_exc()[-1500:].replace("%", "%25").replace("\n", "%0A"))
        raise
