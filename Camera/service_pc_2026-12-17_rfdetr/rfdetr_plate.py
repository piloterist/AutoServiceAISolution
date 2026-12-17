"""Детектор номера RF-DETR (дообучен на кадрах Pan Motors, в т.ч. с поднятыми на подъёмник машинами).

Работает через onnxruntime, без torch. Интерфейс как у детекторов open-image-models:
predict(view_bgr) -> список объектов с .bounding_box (x1,y1,x2,y2 в пикселях вида) и .confidence.
Вход сети - весь вид, сжатый до квадрата (без полей), нормализация ImageNet; выход: dets (cx,cy,w,h в долях)
и labels (логиты классов, столбец 0 - номер).
"""

from dataclasses import dataclass

import cv2
import numpy as np

MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


@dataclass
class _Box:
    x1: int
    y1: int
    x2: int
    y2: int


@dataclass
class _Det:
    bounding_box: _Box
    confidence: float


class RfDetrPlateDetector:
    def __init__(self, model_path: str, sess_options=None, threshold: float = 0.3, class_index: int = 0):
        import onnxruntime as ort

        self.session = ort.InferenceSession(model_path, sess_options=sess_options, providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.size = int(self.session.get_inputs()[0].shape[-1])
        self.threshold = threshold
        self.class_index = class_index

    def predict(self, view) -> list[_Det]:
        height, width = view.shape[:2]
        if height < 8 or width < 8:
            return []
        rgb = cv2.cvtColor(cv2.resize(view, (self.size, self.size), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        x = ((rgb.astype(np.float32) / 255.0 - MEAN) / STD).transpose(2, 0, 1)[None]
        dets, logits = self.session.run(None, {self.input_name: x})
        scores = 1.0 / (1.0 + np.exp(-logits[0, :, self.class_index]))
        out = []
        for (cx, cy, w, h), score in zip(dets[0], scores):
            if score < self.threshold:
                continue
            box = _Box(
                max(0, int((cx - w / 2) * width)),
                max(0, int((cy - h / 2) * height)),
                min(width, int((cx + w / 2) * width)),
                min(height, int((cy + h / 2) * height)),
            )
            if box.x2 > box.x1 and box.y2 > box.y1:
                out.append(_Det(box, float(score)))
        return out
