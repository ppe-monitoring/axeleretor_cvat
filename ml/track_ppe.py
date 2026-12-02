
"""Видеопоток, трекинг людей, привязка СИЗ и контроль зон."""

import argparse
import json
import logging
import os
import re
import threading
import time
import urllib.request
import urllib.error

from collections import Counter, deque
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import yaml
from ultralytics import YOLO


VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv"}
STREAM_PREFIXES = ("rtsp://", "rtsps://", "rtmp://", "http://", "https://")

COLOR_VIOLATION = (0, 0, 255)
COLOR_OK = (0, 200, 0)
COLOR_UNKNOWN = (160, 160, 160)

CODE_TO_ITEM = {
    "NO_HELMET": "helmet",
    "NO_VEST": "vest",
    "NO_GLOVES": "gloves",
}

# Адрес Django можно менять через переменную окружения.
# Локально используется localhost, внутри Docker — http://backend:8000.
DJANGO_API_URL = os.environ.get(
    "DJANGO_API_URL",
    "http://localhost:8000",
).rstrip("/")


# ----------------------------------------------------------------
# Общие функции
# ----------------------------------------------------------------

def load_config(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def setup_logging(log_file):
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def mask_url(url):
    return re.sub(r"//[^/@]*@", "//***@", url)


def resolve_source(value):
    if value.startswith("env:"):
        name = value[4:]
        url = os.environ.get(name)

        if not url:
            raise SystemExit(
                f"Переменная окружения {name} не задана. "
                f'В PowerShell: $env:{name} = "rtsp://..."'
            )

        return url

    return value


def source_kind(source):
    if source.lower().startswith(STREAM_PREFIXES):
        return "stream"

    if source.isdigit():
        return "camera"

    return "file"


# ----------------------------------------------------------------
# Получение зон из Django
# ----------------------------------------------------------------

def fetch_zones(camera_id):
    """Получает активные зоны и обязательные СИЗ камеры из Django."""

    api_key = os.environ.get("ML_API_KEY")

    if not api_key:
        raise RuntimeError(
            "Не задана переменная окружения ML_API_KEY"
        )

    url = (
        f"{DJANGO_API_URL}/api/ml/zones/"
        f"?camera_id={camera_id}"
    )

    request = urllib.request.Request(
        url,
        headers={
            "X-API-Key": api_key,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(
                response.read().decode("utf-8")
            )

    except urllib.error.URLError as error:
        raise RuntimeError(
            f"Не удалось получить зоны из Django: {error}"
        ) from error

    zones = data.get("zones", [])

    logging.info(
        "Получено зон для камеры %s: %s",
        camera_id,
        len(zones),
    )

    return zones


def send_event_to_django(event):
    """Отправляет одно событие ML в Django."""

    api_key = os.environ.get("ML_API_KEY")

    if not api_key:
        logging.error(
            "Не задан ML_API_KEY. Событие не отправлено."
        )
        return False

    url = f"{DJANGO_API_URL}/api/violations/"

    payload = json.dumps(
        event,
        ensure_ascii=False,
    ).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-API-Key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            result = response.read().decode("utf-8")

            logging.info(
                "Событие отправлено в Django: track_id=%s, "
                "zone_id=%s, HTTP %s",
                event.get("track_id"),
                event.get("zone_id"),
                response.status,
            )

            if result:
                logging.info("Ответ Django: %s", result[:500])

            return True

    except urllib.error.HTTPError as error:
        details = error.read().decode(
            "utf-8",
            errors="replace",
        )

        logging.error(
            "Django отклонил событие: HTTP %s | %s",
            error.code,
            details[:1000],
        )

    except urllib.error.URLError as error:
        logging.error(
            "Не удалось отправить событие в Django: %s",
            error,
        )

    except Exception:
        logging.exception("Ошибка отправки события в Django")

    return False


# ----------------------------------------------------------------
# Геометрия зон
# ----------------------------------------------------------------

def point_in_polygon(x, y, polygon):
    """Проверяет, находится ли нормализованная точка внутри полигона."""

    inside = False

    for i in range(len(polygon)):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % len(polygon)]

        if (y1 > y) != (y2 > y):
            intersection_x = (
                (x2 - x1) * (y - y1) / (y2 - y1) + x1
            )

            if x < intersection_x:
                inside = not inside

    return inside


def zone_for_person(person_bbox, frame_width, frame_height, zones):
    """Определяет зону по нескольким точкам в нижней части рамки человека."""

    if not frame_width or not frame_height:
        return None

    x1, y1, x2, y2 = person_bbox

    # Проверяем три точки по ширине на уровне 90% высоты человека.
    sample_y = (y1 + 0.9 * (y2 - y1)) / frame_height

    sample_points = [
        (x1 + 0.25 * (x2 - x1)) / frame_width,
        (x1 + 0.50 * (x2 - x1)) / frame_width,
        (x1 + 0.75 * (x2 - x1)) / frame_width,
    ]

    matching_zones = []

    for zone in zones:
        polygon = zone.get("polygon")

        if not polygon or len(polygon) < 3:
            continue

        # Считаем, сколько точек человека попало в полигон.
        points_inside = sum(
            point_in_polygon(point_x, sample_y, polygon)
            for point_x in sample_points
        )

        if points_inside >= 2:
            matching_zones.append(zone)

    if not matching_zones:
        return None

    # Если полигоны пересекаются, приоритет у опасной зоны.
    matching_zones.sort(
        key=lambda zone: not zone.get("is_dangerous", False)
    )

    return matching_zones[0]


def required_items_for_zone(zone, items_cfg):
    """Возвращает только те виды СИЗ, которые обязательны в зоне."""

    required_codes = set(zone.get("required_ppe") or [])

    result = []

    for code in required_codes:
        item_name = CODE_TO_ITEM.get(code)

        if item_name and item_name in items_cfg:
            result.append(item_name)

    return result


# ----------------------------------------------------------------
# Источники кадров
# ----------------------------------------------------------------

class FileSource:
    """Читает кадры из видеофайла."""

    def __init__(self, path, stride, start_dt):
        self.path = Path(path)
        self.name = self.path.stem
        self.stride = max(1, stride)
        self.start_dt = start_dt

        self.cap = cv2.VideoCapture(str(self.path))

        self.fps = (
            self.cap.get(cv2.CAP_PROP_FPS) or 25.0
            if self.cap.isOpened()
            else 25.0
        )

        self.expected = (
            int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if self.cap.isOpened()
            else 0
        )

    def opened(self):
        return self.cap.isOpened()

    def frames(self):
        index = 0

        while True:
            ok, frame = self.cap.read()

            if not ok:
                break

            if index % self.stride == 0:
                seconds = index / self.fps

                yield (
                    frame,
                    index,
                    seconds,
                    self.start_dt + timedelta(seconds=seconds),
                )

            index += 1

        self.cap.release()

    def close(self):
        self.cap.release()


class StreamSource:
    """Читает RTSP или веб-камеру в отдельном потоке."""

    def __init__(
        self,
        url,
        name,
        assumed_fps=10.0,
        reconnect_delay=3.0,
    ):
        self.url = url
        self.name = name
        self.fps = assumed_fps
        self.reconnect_delay = reconnect_delay

        self.reconnects = 0
        self._frame = None
        self._lock = threading.Lock()
        self._new = threading.Event()
        self._stop = threading.Event()

        os.environ.setdefault(
            "OPENCV_FFMPEG_CAPTURE_OPTIONS",
            "rtsp_transport;tcp",
        )

        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
        )

    def _open(self):
        if self.url.isdigit():
            return cv2.VideoCapture(int(self.url))

        return cv2.VideoCapture(
            self.url,
            cv2.CAP_FFMPEG,
        )

    def _run(self):
        while not self._stop.is_set():
            cap = self._open()

            if not cap.isOpened():
                logging.warning(
                    "Не удалось подключиться к %s, повтор через %.0f с",
                    mask_url(self.url),
                    self.reconnect_delay,
                )

                cap.release()
                self.reconnects += 1
                self._stop.wait(self.reconnect_delay)
                continue

            logging.info(
                "Подключились к %s",
                mask_url(self.url),
            )

            while not self._stop.is_set():
                ok, frame = cap.read()

                if not ok:
                    logging.warning(
                        "Поток прервался, переподключаюсь"
                    )
                    break

                with self._lock:
                    self._frame = frame

                self._new.set()

            cap.release()
            self.reconnects += 1
            self._stop.wait(self.reconnect_delay)

    def opened(self):
        self._thread.start()
        return True

    def read(self, timeout):
        if not self._new.wait(timeout):
            return None

        self._new.clear()

        with self._lock:
            return self._frame

    def frames(self, idle_timeout):
        t0 = time.monotonic()
        index = 0
        idle_since = time.monotonic()

        while True:
            frame = self.read(timeout=1.0)

            if frame is None:
                if (
                    idle_timeout
                    and time.monotonic() - idle_since > idle_timeout
                ):
                    logging.error(
                        "Нет кадров %.0f с, останавливаюсь",
                        idle_timeout,
                    )
                    break

                continue

            idle_since = time.monotonic()

            yield (
                frame,
                index,
                time.monotonic() - t0,
                datetime.now().astimezone(),
            )

            index += 1

    def close(self):
        self._stop.set()


# ----------------------------------------------------------------
# Привязка предметов СИЗ к людям
# ----------------------------------------------------------------

def box_area(box):
    return (
        max(0.0, box[2] - box[0])
        * max(0.0, box[3] - box[1])
    )


def containment(item, person):
    """Доля рамки предмета, расположенная внутри рамки человека."""

    ix1 = max(item[0], person[0])
    iy1 = max(item[1], person[1])
    ix2 = min(item[2], person[2])
    iy2 = min(item[3], person[3])

    inter = (
        max(0.0, ix2 - ix1)
        * max(0.0, iy2 - iy1)
    )

    area = box_area(item)

    return inter / area if area > 0 else 0.0


def assign_items(persons, items, items_cfg, min_containment):
    """Привязывает предметы СИЗ к людям."""

    owned = {
        person["track_id"]: []
        for person in persons
    }

    for item in items:
        lo, hi = items_cfg[item["item"]]["region"]

        center_y = (
            item["bbox"][1] + item["bbox"][3]
        ) / 2

        best = None

        for person in persons:
            top = person["bbox"][1]
            bottom = person["bbox"][3]
            height = bottom - top

            if height <= 0:
                continue

            share = containment(
                item["bbox"],
                person["bbox"],
            )

            if share < min_containment:
                continue

            if not (
                lo <= (center_y - top) / height <= hi
            ):
                continue

            key = (
                share,
                -box_area(person["bbox"]),
            )

            if best is None or key > best[0]:
                best = (key, person)

        if best is not None:
            owned[best[1]["track_id"]].append(item)

    return owned


def observe(person_items, item_name):
    """Определяет наличие или отсутствие СИЗ в текущем кадре."""

    pos = max(
        (
            item["conf"]
            for item in person_items
            if item["item"] == item_name
            and item["polarity"] == "pos"
        ),
        default=0.0,
    )

    neg = max(
        (
            item["conf"]
            for item in person_items
            if item["item"] == item_name
            and item["polarity"] == "neg"
        ),
        default=0.0,
    )

    if neg > pos:
        return "neg", neg

    if pos > 0:
        return "pos", pos

    return "none", 0.0


# ----------------------------------------------------------------
# Состояние человека и принятие решения
# ----------------------------------------------------------------

class TrackState:
    """Хранит историю наблюдений человека."""

    def __init__(self, window, item_names, frame_index):
        self.obs = {
            name: deque(maxlen=window)
            for name in item_names
        }

        self.last_seen = frame_index
        self.last_emit = None
        self.emitted_codes = set()


def decide(state, item_name, rules, absence_on):
    """Определяет нарушение по истории наблюдений."""

    obs = state.obs[item_name]
    n = len(obs)

    if n < rules["min_frames"]:
        return None

    neg = [
        confidence
        for kind, confidence in obs
        if kind == "neg"
    ]

    pos = [
        confidence
        for kind, confidence in obs
        if kind == "pos"
    ]

    if len(neg) / n >= rules["neg_rate_min"]:
        return {
            "confidence": sum(neg) / len(neg),
            "basis": "class",
        }

    if (
        absence_on
        and len(pos) / n <= rules["pos_rate_max"]
    ):
        return {
            "confidence": 1.0 - len(pos) / n,
            "basis": "absence",
        }

    return None


# ----------------------------------------------------------------
# Модели YOLO
# ----------------------------------------------------------------

def track_persons(person_model, frame, cfg):
    """Находит людей и присваивает им track_id."""

    result = person_model.track(
        frame,
        persist=True,
        tracker=cfg["tracker"],
        classes=[0],
        conf=cfg["person_conf"],
        iou=cfg["iou"],
        imgsz=cfg["imgsz"],
        verbose=False,
    )[0]

    boxes = result.boxes

    if boxes is None or len(boxes) == 0:
        return []

    xyxy = boxes.xyxy.tolist()
    confs = boxes.conf.tolist()

    ids = (
        boxes.id.tolist()
        if boxes.id is not None
        else [None] * len(xyxy)
    )

    persons = []

    for box, conf, track_id in zip(xyxy, confs, ids):
        if track_id is None:
            continue

        persons.append({
            "track_id": int(track_id),
            "bbox": [float(value) for value in box],
            "conf": float(conf),
        })

    return persons


def detect_ppe(
    ppe_model,
    frame,
    cfg,
    class_map,
    show_ids,
    thresholds,
    min_conf,
):
    """Находит предметы СИЗ."""

    result = ppe_model.predict(
        frame,
        classes=show_ids,
        conf=min_conf,
        iou=cfg["iou"],
        imgsz=cfg["imgsz"],
        verbose=False,
    )[0]

    boxes = result.boxes

    if boxes is None or len(boxes) == 0:
        return []

    items = []

    for box, cls, conf in zip(
        boxes.xyxy.tolist(),
        boxes.cls.tolist(),
        boxes.conf.tolist(),
    ):
        name = ppe_model.names[int(cls)]

        if conf < thresholds.get(name, cfg["ppe_conf"]):
            continue

        item, polarity = class_map[name]

        items.append({
            "item": item,
            "polarity": polarity,
            "class": name,
            "conf": float(conf),
            "bbox": [float(value) for value in box],
        })

    return items


# ----------------------------------------------------------------
# Отрисовка
# ----------------------------------------------------------------

def draw_frame(frame, persons, owned, person_status, items):
    out = frame.copy()

    for item in items:
        x1, y1, x2, y2 = (
            int(value)
            for value in item["bbox"]
        )

        color = (
            COLOR_VIOLATION
            if item["polarity"] == "neg"
            else COLOR_OK
        )

        cv2.rectangle(
            out,
            (x1, y1),
            (x2, y2),
            color,
            1,
        )

    for person in persons:
        tid = person["track_id"]

        status, codes = person_status[tid]

        color = {
            "violation": COLOR_VIOLATION,
            "ok": COLOR_OK,
        }.get(status, COLOR_UNKNOWN)

        x1, y1, x2, y2 = (
            int(value)
            for value in person["bbox"]
        )

        cv2.rectangle(
            out,
            (x1, y1),
            (x2, y2),
            color,
            2,
        )

        label = (
            f'#{tid} ' + " ".join(codes)
            if codes
            else f"#{tid}"
        )

        (tw, th), base = cv2.getTextSize(
            label,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            1,
        )

        top = max(y1 - th - base, 0)

        cv2.rectangle(
            out,
            (x1, top),
            (x1 + tw, top + th + base),
            color,
            -1,
        )

        cv2.putText(
            out,
            label,
            (x1, top + th),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )

    return out


# ----------------------------------------------------------------
# Обработка одного источника
# ----------------------------------------------------------------

def run_source(source, models, setup, cfg, args, run_id):
    person_model, ppe_model = models

    class_map, show_ids, thresholds, min_conf = setup

    items_cfg = cfg["items"]
    rules = cfg["rules"]
    item_names = list(items_cfg)

    absence = rules.get("absence_enabled", {})

    # Получаем зоны камеры один раз перед обработкой видео.
    zones = (
        fetch_zones(args.camera_id)
        if args.camera_id is not None
        else []
    )

    for zone in zones:
        logging.info(
            "Зона: %s | ID: %s | обязательные СИЗ: %s",
            zone["name"],
            zone["id"],
            zone.get("required_ppe", []),
        )

    if args.camera_id is None:
        logging.warning(
            "Не указан camera-id. Проверка зон и регистрация "
            "событий с zone_id выполняться не будут."
        )

    out_dir = Path(cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    base = out_dir / source.name

    tracks_f = open(
        f"{base}_tracks.jsonl",
        "w",
        encoding="utf-8",
    )

    events_f = open(
        f"{base}_events.jsonl",
        "w",
        encoding="utf-8",
    )

    summaries_f = open(
        f"{base}_summaries.jsonl",
        "w",
        encoding="utf-8",
    )

    is_stream = isinstance(source, StreamSource)

    save_video = (
        args.save_video
        or (not is_stream and not args.no_video)
    )

    writer = None

    # Ключ состояния — пара (track_id, zone_id).
    # Так история нарушений не переносится между зонами.
    states = {}

    seen_in_interval = set()
    violators_in_interval = set()

    next_summary = cfg["events"]["summary_interval_s"]

    events_count = Counter()
    track_ids_seen = set()
    violator_ids = set()

    frames_done = 0
    infer_time = 0.0

    t_start = time.perf_counter()
    last_dt = None

    def write_summary(dt):
        record = {
            "camera_id": args.camera_id,
            "timestamp": dt.isoformat(timespec="milliseconds"),
            "people_checked": len(seen_in_interval),
            "violators": len(violators_in_interval),
            "model_version": cfg["model_version"],
        }

        summaries_f.write(
            json.dumps(record, ensure_ascii=False) + "\n"
        )

        seen_in_interval.clear()
        violators_in_interval.clear()

    frame_iter = (
        source.frames(args.idle_timeout)
        if is_stream
        else source.frames()
    )

    try:
        for frame, index, seconds, dt in frame_iter:
            last_dt = dt

            height, width = frame.shape[:2]

            t0 = time.perf_counter()

            persons = track_persons(
                person_model,
                frame,
                cfg,
            )

            items = (
                detect_ppe(
                    ppe_model,
                    frame,
                    cfg,
                    class_map,
                    show_ids,
                    thresholds,
                    min_conf,
                )
                if persons
                else []
            )

            infer_time += time.perf_counter() - t0

            owned = assign_items(
                persons,
                items,
                items_cfg,
                rules["min_containment"],
            )

            person_status = {}
            person_records = []

            for person in persons:
                tid = person["track_id"]

                # Определяем зону по положению человека.
                zone = zone_for_person(
                    person["bbox"],
                    width,
                    height,
                    zones,
                )

                if zone is None:
                    person_status[tid] = ("unknown", [])

                    person_records.append({
                        "track_id": tid,
                        "bbox": [
                            round(v, 1)
                            for v in person["bbox"]
                        ],
                        "confidence": round(person["conf"], 3),
                        "judged": False,
                        "zone_id": None,
                        "items": {},
                        "status": "outside_zone",
                        "violations": [],
                    })

                    continue

                zone_id = zone["id"]

                required_items = required_items_for_zone(
                    zone,
                    items_cfg,
                )

                # Если в зоне нет обязательных СИЗ,
                # проверять нечего.
                if not required_items:
                    person_status[tid] = ("unknown", [])

                    person_records.append({
                        "track_id": tid,
                        "bbox": [
                            round(v, 1)
                            for v in person["bbox"]
                        ],
                        "confidence": round(person["conf"], 3),
                        "judged": False,
                        "zone_id": zone_id,
                        "items": {},
                        "status": "no_rules",
                        "violations": [],
                    })

                    continue

                state_key = (tid, zone_id)

                state = states.setdefault(
                    state_key,
                    TrackState(
                        rules["window"],
                        item_names,
                        index,
                    ),
                )

                state.last_seen = index

                judged = (
                    person["bbox"][3] - person["bbox"][1]
                ) / height >= rules["min_person_height_frac"]

                frame_view = {}

                if judged:
                    for name in required_items:
                        kind, conf = observe(
                            owned[tid],
                            name,
                        )

                        state.obs[name].append((kind, conf))
                        frame_view[name] = kind

                    seen_in_interval.add(tid)
                    track_ids_seen.add(tid)

                active = {}

                if judged:
                    for name in required_items:
                        verdict = decide(
                            state,
                            name,
                            rules,
                            absence.get(name, False),
                        )

                        if verdict:
                            code = items_cfg[name]["code"]
                            active[code] = verdict

                if active:
                    violators_in_interval.add(tid)
                    violator_ids.add(tid)

                enough_data = (
                    judged
                    and all(
                        len(state.obs[name]) >= rules["min_frames"]
                        for name in required_items
                    )
                )

                status = (
                    "violation"
                    if active
                    else "ok"
                    if enough_data
                    else "unknown"
                )

                person_status[tid] = (
                    status,
                    sorted(active),
                )

                # Запись события нарушения.
                if active:
                    new_codes = (
                        set(active) - state.emitted_codes
                    )

                    due = (
                        state.last_emit is None
                        or seconds - state.last_emit
                        >= cfg["events"]["interval_s"]
                    )

                    if new_codes or due:
                        event = {
                            "event_id": (
                                f"{run_id}-t{tid}-z{zone_id}-f{index}"
                            ),
                            "camera_id": args.camera_id,
                            "zone_id": zone_id,
                            "video_id": args.video_id,
                            "track_id": tid,
                            "frame_number": index,
                            "timestamp": dt.isoformat(
                                timespec="milliseconds"
                            ),
                            "frame_width": width,
                            "frame_height": height,
                            "model_version": cfg["model_version"],
                            "bbox": [
                                round(v, 1)
                                for v in person["bbox"]
                            ],
                            "violations": [
                                {
                                    "code": code,
                                    "confidence": round(
                                        verdict["confidence"],
                                        3,
                                    ),
                                }
                                for code, verdict
                                in sorted(active.items())
                            ],
                        }

                        events_f.write(
                            json.dumps(
                                event,
                                ensure_ascii=False,
                            ) + "\n"
                        )

                        # Отправляем событие в Django.
                        send_event_to_django(event)

                        events_count.update(list(active))
                        state.last_emit = seconds
                        state.emitted_codes |= set(active)

                else:
                    state.emitted_codes = set()

                person_records.append({
                    "track_id": tid,
                    "bbox": [
                        round(v, 1)
                        for v in person["bbox"]
                    ],
                    "confidence": round(person["conf"], 3),
                    "judged": judged,
                    "zone_id": zone_id,
                    "zone_name": zone["name"],
                    "required_ppe": required_items,
                    "items": frame_view,
                    "status": status,
                    "violations": [
                        {
                            "code": code,
                            "confidence": round(
                                verdict["confidence"],
                                3,
                            ),
                            "basis": verdict["basis"],
                        }
                        for code, verdict in sorted(active.items())
                    ],
                })

            # Запись информации о кадре.
            tracks_f.write(
                json.dumps(
                    {
                        "source": source.name,
                        "frame_id": index,
                        "timestamp_s": round(seconds, 3),
                        "time": dt.isoformat(
                            timespec="milliseconds"
                        ),
                        "persons": person_records,
                    },
                    ensure_ascii=False,
                ) + "\n"
            )

            if save_video or args.show:
                annotated = draw_frame(
                    frame,
                    persons,
                    owned,
                    person_status,
                    items,
                )

                if save_video:
                    if writer is None:
                        writer = cv2.VideoWriter(
                            f"{base}_tracked.mp4",
                            cv2.VideoWriter_fourcc(*"mp4v"),
                            source.fps / getattr(
                                source,
                                "stride",
                                1,
                            ),
                            (width, height),
                        )

                    writer.write(annotated)

                if args.show:
                    cv2.imshow(
                        "track_ppe (q - выход)",
                        annotated,
                    )

                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        logging.info("Остановлено пользователем")
                        break

            if seconds >= next_summary:
                write_summary(dt)

                next_summary += cfg["events"]["summary_interval_s"]

            # Удаляем давно неактивные треки.
            if frames_done % 200 == 0:
                expired = [
                    key
                    for key, state in states.items()
                    if index - state.last_seen > 600
                ]

                for key in expired:
                    del states[key]

            frames_done += 1

            if args.max_frames and frames_done >= args.max_frames:
                break

            if args.max_seconds and seconds >= args.max_seconds:
                break

    except KeyboardInterrupt:
        logging.info("Остановлено (Ctrl+C)")

    finally:
        if last_dt is not None and (
            seen_in_interval or violators_in_interval
        ):
            write_summary(last_dt)

        for file in (
            tracks_f,
            events_f,
            summaries_f,
        ):
            file.close()

        if writer is not None:
            writer.release()

        if args.show:
            cv2.destroyAllWindows()

        source.close()

    total = time.perf_counter() - t_start

    logging.info(
        "%s | кадров обработано: %d | средний FPS: %.1f | "
        "нейросети: %.1f мс/кадр",
        source.name,
        frames_done,
        frames_done / total if total > 0 else 0.0,
        infer_time / frames_done * 1000 if frames_done else 0.0,
    )

    logging.info(
        "%s | людей оценено: %d, из них с нарушением: %d",
        source.name,
        len(track_ids_seen),
        len(violator_ids),
    )

    logging.info(
        "%s | событий по кодам: %s",
        source.name,
        dict(events_count) if events_count else "нет",
    )


# ----------------------------------------------------------------
# Запуск
# ----------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Трекинг людей, СИЗ и контроль зон"
    )

    parser.add_argument(
        "--source",
        required=True,
        help="Файл, папка, RTSP, номер веб-камеры или env:ИМЯ",
    )

    parser.add_argument(
        "--config",
        default="pipeline.yaml",
        help="Файл настроек",
    )

    parser.add_argument(
        "--camera-id",
        type=int,
        default=None,
        help="ID камеры в бэкенде",
    )

    parser.add_argument(
        "--video-id",
        type=int,
        default=None,
        help="ID видео в бэкенде",
    )

    parser.add_argument(
        "--start-time",
        help="Время начала файла, ISO",
    )

    parser.add_argument(
        "--run-id",
        help="Метка запуска",
    )

    parser.add_argument(
        "--stride",
        type=int,
        default=1,
        help="Для файлов: брать каждый N-й кадр",
    )

    parser.add_argument(
        "--show",
        action="store_true",
        help="Показывать окно",
    )

    parser.add_argument(
        "--save-video",
        action="store_true",
        help="Сохранять видео",
    )

    parser.add_argument(
        "--no-video",
        action="store_true",
        help="Не сохранять видео",
    )

    parser.add_argument(
        "--max-seconds",
        type=float,
        default=0,
        help="Остановиться через N секунд",
    )

    parser.add_argument(
        "--max-frames",
        type=int,
        default=0,
        help="Остановиться после N кадров",
    )

    parser.add_argument(
        "--idle-timeout",
        type=float,
        default=60,
        help="Поток: остановиться при отсутствии кадров",
    )

    args = parser.parse_args()

    cfg = load_config(args.config)

    setup_logging(cfg["log_file"])

    run_id = (
        args.run_id
        or datetime.now().strftime("%Y%m%d%H%M%S")
    )

    start_dt = (
        datetime.fromisoformat(args.start_time)
        if args.start_time
        else datetime.now()
    ).astimezone()

    value = resolve_source(args.source)
    kind = source_kind(value)

    logging.info(
        "Загружаем модели: люди %s, СИЗ %s (версия %s)",
        cfg["person_model"],
        cfg["ppe_model"],
        cfg["model_version"],
    )

    ppe_model = YOLO(cfg["ppe_model"])

    class_map = {}

    for item, spec in cfg["items"].items():
        class_map[spec["positive"]] = (item, "pos")
        class_map[spec["negative"]] = (item, "neg")

    unknown = [
        name
        for name in class_map
        if name not in ppe_model.names.values()
    ]

    for name in unknown:
        logging.warning(
            "Класс '%s' из pipeline.yaml не найден в модели СИЗ",
            name,
        )

    show_ids = sorted(
        index
        for index, name in ppe_model.names.items()
        if name in class_map
    )

    if not show_ids:
        logging.error(
            "Ни один класс СИЗ из pipeline.yaml не найден в модели"
        )
        return

    thresholds = {
        key: float(value)
        for key, value in (
            cfg.get("ppe_class_conf") or {}
        ).items()
    }

    min_conf = min(
        [cfg["ppe_conf"]] + list(thresholds.values())
    )

    setup = (
        class_map,
        show_ids,
        thresholds,
        min_conf,
    )

    sources = []

    if kind == "file":
        path = Path(value)

        if path.is_dir():
            sources = [
                ("file", item)
                for item in sorted(path.iterdir())
                if item.suffix.lower() in VIDEO_EXTENSIONS
            ]

        elif path.is_file():
            sources = [("file", path)]

    else:
        sources = [(kind, value)]

    if not sources:
        logging.error(
            "Источник не найден: %s",
            mask_url(value),
        )
        return

    for kind_i, item in sources:
        # Отдельная модель людей для каждого источника.
        person_model = YOLO(cfg["person_model"])

        if kind_i == "file":
            source = FileSource(
                item,
                args.stride,
                start_dt,
            )

            if not source.opened():
                logging.error(
                    "Не удалось открыть видео: %s",
                    item,
                )
                continue

        else:
            name = (
                f"{'camera' if kind_i == 'camera' else 'stream'}_"
                f"{datetime.now():%Y%m%d_%H%M%S}"
            )

            source = StreamSource(
                item,
                name,
                assumed_fps=cfg.get("stream_fps", 10.0),
            )

            source.opened()

        logging.info(
            "Источник: %s",
            source.name,
        )

        run_source(
            source,
            (person_model, ppe_model),
            setup,
            cfg,
            args,
            run_id,
        )


if __name__ == "__main__":
    main()
