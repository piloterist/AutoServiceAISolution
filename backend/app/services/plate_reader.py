"""Чтение госномера с фотографии (телефон механика): детектор номера + OCR, оба ONNX на CPU.

Те же модели и тот же разбор по шаблону российского номера, что и на узле камер (Camera/plates.py,
plate_pipeline.py): OCR отдаёт вероятности символов по 10 позициям, строка собирается по шаблону
Б Ц Ц Ц Б Б + регион 2-3 цифры (буквы - только 12 кириллически похожих на латиницу).

Библиотеки (onnxruntime, opencv, open-image-models, fast-plate-ocr) подгружаются при первом чтении;
если их нет в окружении - PlateReaderUnavailable, и ручной ввод номера продолжает работать.
Модели скачиваются библиотеками при первом запуске.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DETECTOR_MODEL = "yolo-v9-t-640-license-plate-end2end"
OCR_MODEL = "cct-xs-v2-global-model"
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"
SLOTS = 10
LAT_LETTERS = "ABEKMHOPCTYX"
CYR_LETTERS = "АВЕКМНОРСТУХ"
_LAT_TO_CYR = str.maketrans(LAT_LETTERS, CYR_LETTERS)
_INDEX = {char: i for i, char in enumerate(ALPHABET)}
_LET = [_INDEX[c] for c in LAT_LETTERS]
_DIG = [_INDEX[c] for c in "0123456789"]
_PAD = _INDEX["_"]
# Допустимые символы по позициям: Б Ц Ц Ц Б Б Ц Ц [Ц|пусто] пусто
CLASSES = [_LET, _DIG, _DIG, _DIG, _LET, _LET, _DIG, _DIG, _DIG + [_PAD], [_PAD]]
PREFIX_LEN = 6
CROP_PADS = (0.0, 0.05)  # доли ширины/высоты номера, добавляемые к рамке детектора
MAX_SIDE = 960  # номер снимают вплотную и крупно; детектор всё равно сжимает вход до ~640
RELIABLE_MIN_CONFIDENCE = 0.80
TIGHT_MIN_CONFIDENCE = 0.90  # быстрый путь (без детектора) принимаем только при такой уверенности


class PlateReaderUnavailable(Exception):
    """Нет библиотек распознавания в этом окружении."""


@dataclass(frozen=True)
class PlateReading:
    plate: str | None  # кириллицей, без пробелов; None - номер на фото не найден
    confidence: float  # минимум уверенности по первым 6 позициям, 0..1
    reliable: bool
    method: str = "detector"  # "ocr" - снимок уже вырезан по рамке, детектор не нужен
    elapsed_ms: int = 0


def decode(mean) -> tuple[str, list[float]]:
    """Матрица вероятностей (SLOTS x ALPHABET) -> (номер кириллицей, уверенность по позициям)."""
    chars, confidences = [], []
    for slot, allowed in enumerate(CLASSES):
        sub = mean[slot, allowed]
        k = int(sub.argmax())
        chars.append(ALPHABET[allowed[k]])
        confidences.append(float(sub[k] / max(float(sub.sum()), 1e-9)))
    return "".join(chars).replace("_", "").translate(_LAT_TO_CYR), confidences


class _Models:
    def __init__(self) -> None:
        try:
            import cv2  # noqa: F401
            import numpy  # noqa: F401
            import onnxruntime as ort
            from fast_plate_ocr import LicensePlateRecognizer
            from open_image_models import create_detector
        except ImportError as exc:  # pragma: no cover - зависит от окружения
            raise PlateReaderUnavailable(str(exc)) from exc
        ort.set_default_logger_severity(4)
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
        options.inter_op_num_threads = 1
        self.detector = create_detector(DETECTOR_MODEL, sess_options=options)
        self.ocr = LicensePlateRecognizer(OCR_MODEL, sess_options=options)

    def probs(self, rgb_crop):
        import numpy as np
        from fast_plate_ocr.inference.plate_recognizer import (
            _load_image_from_source,
            preprocess_image,
        )

        x = preprocess_image(_load_image_from_source(rgb_crop, self.ocr.config))
        out = self.ocr.model.run([self.ocr.plate_output_name], {"input": x})[0]
        return np.asarray(out).reshape(self.ocr.config.max_plate_slots, len(ALPHABET))


_models: _Models | None = None
_lock = threading.Lock()


def _get_models() -> _Models:
    global _models
    with _lock:
        if _models is None:
            _models = _Models()
        return _models


def warm_up() -> None:
    """Загрузка моделей заранее (в фоне при старте), чтобы первый механик не ждал скачивания."""
    try:
        _get_models()
    except Exception:  # noqa: BLE001 - необязательно: ручной ввод номера работает и без модели
        logger.warning("plate reader warm-up failed", exc_info=True)


def read_plate(image_bytes: bytes, tight: bool = False) -> PlateReading:
    """Номер с фотографии: самая крупная рамка номера, OCR по двум вырезкам, усреднение.

    tight=True - снимок вырезан телефоном по рамке «номер сюда»: сначала OCR прямо по нему
    (около 10 мс вместо ~300 мс на детектор); не уверен - обычный путь с детектором."""
    started = time.monotonic()
    models = _get_models()
    import cv2
    import numpy as np

    frame = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Не удалось прочитать изображение")
    height, width = frame.shape[:2]
    longest = max(height, width)
    if longest > MAX_SIDE:
        scale = MAX_SIDE / longest
        frame = cv2.resize(frame, (round(width * scale), round(height * scale)))
        height, width = frame.shape[:2]

    if tight:
        probs = models.probs(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        plate, confidences = decode(probs)
        confidence = min(confidences[:PREFIX_LEN])
        if len(plate) >= 8 and confidence >= TIGHT_MIN_CONFIDENCE:
            elapsed = int((time.monotonic() - started) * 1000)
            logger.info("plate read (ocr only) in %d ms (%dx%d)", elapsed, width, height)
            return PlateReading(plate, confidence, True, "ocr", elapsed)

    results = models.detector.predict(frame)
    if not results:
        return PlateReading(None, 0.0, False, "detector", int((time.monotonic() - started) * 1000))
    best = max(results, key=lambda r: (r.bounding_box.x2 - r.bounding_box.x1) * r.confidence)
    box = best.bounding_box
    plate_w, plate_h = box.x2 - box.x1, box.y2 - box.y1
    variants = []
    for pad in CROP_PADS:
        pad_x, pad_y = int(pad * plate_w), int(pad * plate_h)
        crop = frame[
            max(0, box.y1 - pad_y) : min(height, box.y2 + pad_y),
            max(0, box.x1 - pad_x) : min(width, box.x2 + pad_x),
        ]
        if crop.size:
            variants.append(models.probs(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)))
    if not variants:
        return PlateReading(None, 0.0, False)
    plate, confidences = decode(np.mean(variants, axis=0))
    confidence = min(confidences[:PREFIX_LEN])
    elapsed = int((time.monotonic() - started) * 1000)
    logger.info("plate read (detector) in %d ms (%dx%d)", elapsed, width, height)
    return PlateReading(
        plate or None, confidence, confidence >= RELIABLE_MIN_CONFIDENCE, "detector", elapsed
    )
