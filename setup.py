"""처음 한 번: 분석 모델(약 300MB)을 받고 확인값을 맞춰 본다. 이미 받은 모델은 건너뛴다.
실행: 맥 env/bin/python -B setup.py, 윈도우 env\\Scripts\\python.exe -B setup.py"""
import hashlib, json, pathlib, platform, shutil, urllib.request

HERE = pathlib.Path(__file__).resolve().parent


def digest(path):
    with open(path, "rb") as f: return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    import common   # 명령 창 글자 설정
    if (platform.system(), platform.machine()) not in (("Darwin", "arm64"), ("Windows", "AMD64")): print("시험해 보지 않은 컴퓨터입니다. 안 될 수도 있습니다")
    common.heif()
    (HERE / "models").mkdir(exist_ok=True)
    for m in json.loads((HERE / "models.json").read_text(encoding="utf8")):
        f = HERE / "models" / m["name"]
        if f.exists() and digest(f) == m["sha256"]: print(f"  {m['name']}: 이미 있음"); continue
        print(f"  {m['name']}: {m['megabytes']}MB 받는 중", flush=True); t = f.with_suffix(".part")
        with urllib.request.urlopen(m["url"], timeout=60) as r, open(t, "wb") as o: shutil.copyfileobj(r, o, 1 << 20)
        if digest(t) != m["sha256"]: t.unlink(); raise SystemExit(f"{m['name']} 파일이 예상과 다릅니다. 인터넷 연결을 확인하고 다시 실행하세요")
        t.replace(f)
    import faces
    faces.session("sface.onnx"); faces.session("glintr100.onnx"); print("준비 완료")


if __name__ == "__main__": main()
