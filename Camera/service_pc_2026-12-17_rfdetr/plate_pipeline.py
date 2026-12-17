"""Кадр -> номер: детектор номера (YOLOv9, ONNX) + OCR (CCT-xs-v2, ONNX), оба на CPU.

Берётся самый крупный номер в кадре. Детектор можно ограничить областью кадра
(detect_roi, доли 0..1: [x1, y1, x2, y2]) - так далёкие номера крупнее для сети.
OCR отдаёт не строку, а вероятности символов по позициям (plates.py декодирует их по шаблону
российского номера и суммирует по кадрам). На размеченных кадрах эта модель с плотной
вырезкой читала первые 6 символов в 93-100% кадров на 3-5 м (прежняя cct-s-v1 - в 3-70%).
Модели скачиваются при первом запуске в кэш библиотек.
"""

import logging
import os
import time
import warnings
from pathlib import Path

import cv2
import numpy as np

import plates
from bay_tracker import Detection

DETECTOR_MODEL = "yolo-v9-t-640-license-plate-end2end"
OCR_MODEL = "cct-xs-v2-global-model"
OCR_MIN_WIDTH = 80  # мельче номер не читаем: OCR на нём только шумит
# Доли ширины/высоты номера, добавляемые к рамке детектора. Плотная вырезка читалась лучше
# широкой; усредняем два варианта.
CROP_PADS = (0.0, 0.05)

# Второй, более крупный детектор (YOLOv9-s): находит грязные/мелкие номера, которые первый пропускает
# (2026-12-16, Бокс 1: номер в снегу на решётке, 165 px из 1280). Файл лежит в models/ рядом с
# узлом; нет файла - пробуем скачать библиотекой; не вышло - работаем с одним детектором.
SECOND_MODEL_FILE = "yolo-v9-s-608-license-plates-end2end.onnx"
SECOND_MODEL_NAME = "yolo-v9-s-608-license-plate-end2end"
# Основной детектор для боксов: RF-DETR, дообученный на кадрах Pan Motors (2026-12-17; на непросмотренных
# при обучении кадрах нашёл номер в 37 из 37, в т.ч. 19 из 19 на поднятых машинах; прежняя схема - 84%).
# Нет файла или не загрузился - работаем по-старому.
RFDETR_MODEL_FILE = "rfdetr-plates.onnx"
RFDETR_THRESHOLD = 0.35
# Порядок поиска без заданной области (detect_roi пусто или весь кадр): обычный проход по всему кадру
# (как раньше); если номера нет - глубокий поиск: сначала нижняя часть кадра (номер обычной машины),
# потом верх (машина на подъёмнике), каждый раз два детектора.
# Две половины (с нахлёстом): сеть сжимает вход до ~600 px, и на половине кадра номер вдвое крупнее.
LOWER_VIEWS = ((0.0, 0.4, 0.6, 1.0), (0.4, 0.4, 1.0, 1.0))
# Машина на подъёмнике: номер у самого верха кадра (иногда обрезан краем). Скользящие окна по верху,
# каждое примерно квадратное для сети (2026-12-16, Бокс 1: номер на y=30 из 720 не находился).
TOP_VIEWS = (
    (0.0, 0.0, 0.6, 0.35),
    (0.15, 0.0, 0.75, 0.4),
    (0.3, 0.0, 0.9, 0.4),
    (0.4, 0.0, 1.0, 0.4),
)
UPPER_VIEW = (0.0, 0.0, 1.0, 0.5)
DEEP_MIN_WIDTH = 60  # px: мельче рамка в глубоком поиске - не номер
FULL_VIEW = (0.0, 0.0, 1.0, 1.0)  # обычный поиск (как работало раньше), он всегда первый


class PlatePipeline:
    def __init__(
        self,
        roi: list[float] | None = None,
        detector_model: str = DETECTOR_MODEL,
        layered: bool = False,
    ):
        # layered: боксы - нижняя часть кадра, потом верхняя, два детектора. Ворота: как раньше.
        warnings.filterwarnings("ignore")
        logging.disable(logging.WARNING)
        import onnxruntime as ort

        ort.set_default_logger_severity(4)  # без шума про «merge shape info»
        from fast_plate_ocr import LicensePlateRecognizer
        from open_image_models import create_detector

        # По умолчанию onnxruntime берёт все ядра и крутит их вхолостую: на ноутбуке кадр стоил
        # ~2 с процессорного времени вместо ~0,12 с. Один поток без холостого ожидания: так и
        # быстрее в сумме, и камеры (по потоку на камеру) не мешают друг другу.
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.roi = roi if roi and len(roi) == 4 else None
        if self.roi is not None and tuple(self.roi) == (0.0, 0.0, 1.0, 1.0):
            self.roi = None  # весь кадр = область не задана
        self.detector = create_detector(detector_model, sess_options=options)
        self.layered = layered
        self.hint = None  # (область, детектор), где номер нашли в прошлый раз
        self.next_deep = 0.0
        self.deep_interval = 15.0  # секунд между глубокими поисками, если ничего не найдено
        self.second = self._load_second(create_detector, options) if layered else None
        self.primary = self._load_rfdetr(options) if layered else None
        self.ocr = LicensePlateRecognizer(OCR_MODEL, sess_options=options)

    @staticmethod
    def _load_rfdetr(options):
        local = Path(os.environ.get("ESP_MODELS_DIR") or Path(__file__).resolve().parent / "models") / RFDETR_MODEL_FILE
        if not local.exists():
            return None
        try:
            from rfdetr_plate import RfDetrPlateDetector

            return RfDetrPlateDetector(str(local), sess_options=options, threshold=RFDETR_THRESHOLD)
        except Exception:  # noqa: BLE001 - необязателен
            return None

    @staticmethod
    def _load_second(create_detector, options):
        local = Path(os.environ.get("ESP_MODELS_DIR") or Path(__file__).resolve().parent / "models") / SECOND_MODEL_FILE
        attempts = []
        if local.exists():
            attempts.append(
                lambda: create_detector(
                    str(local), backend="yolo_v9", class_labels=["license_plate"], sess_options=options
                )
            )
        attempts.append(lambda: create_detector(SECOND_MODEL_NAME, sess_options=options))
        for attempt in attempts:
            try:
                return attempt()
            except Exception:  # noqa: BLE001 - второй детектор необязателен
                continue
        return None

    def _probs(self, rgb_crop) -> np.ndarray:
        # Внутренние функции библиотеки (версия закреплена в requirements.txt): нужны сырые
        # вероятности, а публичный run() отдаёт только готовую строку.
        from fast_plate_ocr.inference.plate_recognizer import (
            _load_image_from_source,
            preprocess_image,
        )

        x = preprocess_image(_load_image_from_source(rgb_crop, self.ocr.config))
        out = self.ocr.model.run([self.ocr.plate_output_name], {"input": x})[0]
        return np.asarray(out).reshape(self.ocr.config.max_plate_slots, len(plates.ALPHABET))

    def _try(self, frame, region, detector, deep: bool = False) -> Detection | None:
        height, width = frame.shape[:2]
        x0, y0 = int(region[0] * width), int(region[1] * height)
        view = frame[y0 : int(region[3] * height), x0 : int(region[2] * width)]
        results = detector.predict(view)
        if deep:
            # Глубокий поиск ловит слабые срабатывания: берём только рамки, похожие на номер
            # (2026-12-16: рамка 31x21 px на шапке механика, 0,35).
            results = [
                r
                for r in results
                if (r.bounding_box.x2 - r.bounding_box.x1) >= DEEP_MIN_WIDTH
                and 2.2 <= (r.bounding_box.x2 - r.bounding_box.x1) / max(1, r.bounding_box.y2 - r.bounding_box.y1) <= 6.5
            ]
        return self._read(view, results, x0, y0) if results else None

    def detect(self, frame) -> Detection | None:
        # Обычный путь - как раньше: один детектор по заданной области (или всему кадру). Дорого
        # (14 запусков детектора, 3-5 с на ноутбуке) искать только там, где он ничего не нашёл, и не чаще раза в
        # deep_interval секунд; найденное место и детектор запоминаются (следующие кадры - один запуск).
        if not self.layered:
            return self._try(frame, self.roi or FULL_VIEW, self.detector)
        if self.hint is not None:
            found = self._try(frame, *self.hint)
            if found is not None:
                return found
            self.hint = None
        if self.primary is not None:
            found = self._try(frame, self.roi or FULL_VIEW, self.primary)
            if found is not None:
                self.hint = (self.roi or FULL_VIEW, self.primary)
                return found
        found = self._try(frame, self.roi or FULL_VIEW, self.detector)
        if found is not None or self.roi:
            return found
        now = time.monotonic()
        if now < self.next_deep:
            return None
        for region in (*LOWER_VIEWS, *TOP_VIEWS, UPPER_VIEW):
            for detector in (self.detector, self.second):
                if detector is None:
                    continue
                found = self._try(frame, region, detector, deep=True)
                if found is not None:
                    self.hint = (region, detector)
                    return found
        self.next_deep = time.monotonic() + self.deep_interval
        return None

    def _read(self, view, results, x0: int, y0: int) -> Detection:
        best = max(results, key=lambda r: (r.bounding_box.x2 - r.bounding_box.x1) * r.confidence)
        box = best.bounding_box
        plate_w, plate_h = box.x2 - box.x1, box.y2 - box.y1
        probs = None
        if plate_w >= OCR_MIN_WIDTH:
            vh, vw = view.shape[:2]
            variants = []
            for pad in CROP_PADS:
                pad_x, pad_y = int(pad * plate_w), int(pad * plate_h)
                crop = view[
                    max(0, box.y1 - pad_y) : min(vh, box.y2 + pad_y),
                    max(0, box.x1 - pad_x) : min(vw, box.x2 + pad_x),
                ]
                if crop.size:
                    variants.append(self._probs(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)))
            if variants:
                probs = np.mean(variants, axis=0)
        return Detection(
            cx=x0 + (box.x1 + box.x2) / 2,
            cy=y0 + (box.y1 + box.y2) / 2,
            width=float(plate_w),
            conf=float(best.confidence),
            probs=probs,
        )


def jpeg_bytes(frame, max_width: int = 1920, quality: int = 85) -> bytes | None:
    """Кадр в JPEG для отправки, уменьшенный до max_width."""
    height, width = frame.shape[:2]
    if width > max_width:
        frame = cv2.resize(frame, (max_width, round(height * max_width / width)))
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return encoded.tobytes() if ok else None
