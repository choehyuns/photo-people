# 함께 쓰는 외부 자료

저장소에는 넣지 않고, `setup.py` 와 `requirements.txt` 로 각자 내려받는다.

| 자료 | 쓰는 곳 | 사용 조건 |
|---|---|---|
| [YuNet](https://huggingface.co/opencv/face_detection_yunet) (OpenCV Zoo) | 얼굴 찾기 | MIT |
| [SFace](https://huggingface.co/opencv/face_recognition_sface) (OpenCV Zoo) | 얼굴 구분 | Apache 2.0 |
| [AuraFace v1](https://huggingface.co/fal/AuraFace-v1) (fal) 의 `glintr100.onnx` | 얼굴 구분 | Apache 2.0 |
| numpy, opencv-python-headless, onnxruntime, Pillow | 계산과 사진 읽기 | 각 패키지의 라이선스 |
