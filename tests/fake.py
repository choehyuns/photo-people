"""시험용 가짜 프로젝트. 얼굴 사진 없이, 사람마다 정해 둔 무작위 방향에 잡음을 섞어 얼굴 특징값을 흉내 낸다."""
import pathlib, sys, tempfile; sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np
import common
from PIL import Image

PEOPLE, PHOTOS = 14, 160


def project():
    root = pathlib.Path(tempfile.mkdtemp(prefix="photo-people-test-")).resolve(); common.WORK = root / "work"; r = np.random.default_rng(7); src = root / ("행사 사진, 모음" if common.WINDOWS else "행사: 사진, 모음")   # 윈도우 폴더 이름에는 콜론을 못 쓴다
    for i in range(PHOTOS):
        f = src / ("첫날" if i % 2 else "둘째 날") / f"IMG_{i // 2:04}.jpg"; f.parent.mkdir(parents=True, exist_ok=True); e = Image.Exif(); e[272] = "Camera"; e.get_ifd(0x8769)[36867] = f"2026:01:01 {10 + i // 40:02}:{i % 40:02}:{0 if i % 4 else 1:02}"
        Image.fromarray(r.integers(0, 255, (60, 90, 3), np.uint8)).save(f, exif=e)
    p = common.add_project(src); idx = p.scan(); c = p.connect(); who = r.normal(size=(PEOPLE, 640)); unit = lambda v: (v / np.linalg.norm(v)).astype(np.float32); truth = {}
    for k in sorted(idx, key=lambda k: idx[k]["path"]):
        here = r.choice(PEOPLE, r.integers(2, 7), replace=False)
        for x, a in enumerate(here):
            blur = r.random() < .15; v = who[a] / np.linalg.norm(who[a]) + r.normal(size=640) * (.062 if blur else .02); big = float(r.choice([.03, .12, .2]))
            q = c.execute("insert into face(photo,x,y,w,h,px,det,yaw,sharp,norm,big,emb,emb2,jpg) values(?,?,.2,.1,.2,?,?,?,?,40,?,?,?,x'')", (k, .1 + x * .12, 120, .72 if blur else .93, .05, .05, big, unit(v[:512]).tobytes(), unit(v[512:]).tobytes())); truth[q.lastrowid] = int(a)
        c.execute("insert into photo values(?,?)", (k, len(here))); c.execute("insert into pic values(?,x'',?)", (k, r.integers(0, 255, 3072, np.uint8).tobytes()))
    c.close(); return root, p, truth
