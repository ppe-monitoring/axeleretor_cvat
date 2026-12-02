
"""Автоматический worker: получает видео из Django и запускает ML."""

import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


ML_DIR = Path(__file__).resolve().parent
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/app/media"))

API_URL = os.environ.get(
    "DJANGO_API_URL",
    "http://backend:8000",
).rstrip("/")

API_KEY = os.environ.get("ML_API_KEY", "")
POLL_INTERVAL = int(os.environ.get("WORKER_POLL_INTERVAL", "5"))

LOG_DIR = ML_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_DIR / "worker.log", encoding="utf-8"),
    ],
)

logger = logging.getLogger("ml-worker")


def api_request(payload):
    """Отправляет запрос к очереди Django."""

    if not API_KEY:
        raise RuntimeError("Не задана переменная ML_API_KEY")

    request = urllib.request.Request(
        f"{API_URL}/api/ml/videos/",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-API-Key": API_KEY,
        },
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def claim_video():
    """Забирает одно видео из очереди."""

    result = api_request({"action": "claim"})
    return result.get("video")


def update_status(video_id, status, error=""):
    """Сообщает Django о результате обработки."""

    return api_request({
        "video_id": video_id,
        "status": status,
        "error": error,
    })


def process_video(video):
    """Запускает обработку одного видео."""

    video_id = video["id"]
    camera_id = video["camera_id"]
    relative_path = Path(video["file_path"])

    # Не разрешаем выходить за пределы MEDIA_ROOT.
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise ValueError("Некорректный путь к видео")

    video_path = (MEDIA_ROOT / relative_path).resolve()
    media_root = MEDIA_ROOT.resolve()

    if not video_path.is_relative_to(media_root):
        raise ValueError("Путь к видео выходит за пределы MEDIA_ROOT")

    if not video_path.is_file():
        raise FileNotFoundError(
            f"Видео не найдено: {video_path}"
        )

    script = ML_DIR / "track_ppe.py"
    config = ML_DIR / "pipeline.yaml"

    if not script.is_file():
        raise FileNotFoundError(f"Не найден скрипт: {script}")

    if not config.is_file():
        raise FileNotFoundError(f"Не найден конфиг: {config}")

    command = [
        sys.executable,
        str(script),
        "--source", str(video_path),
        "--config", str(config),
        "--camera-id", str(camera_id),
        "--video-id", str(video_id),
    ]

    logger.info(
        "Запускаю видео ID=%s, камера ID=%s, файл=%s",
        video_id,
        camera_id,
        video.get("original_name"),
    )

    result = subprocess.run(
        command,
        cwd=ML_DIR,
        check=False,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"track_ppe.py завершился с кодом {result.returncode}"
        )

    logger.info("Видео ID=%s успешно обработано", video_id)


def main():
    if not API_KEY:
        logger.error("Не задан ML_API_KEY")
        sys.exit(1)

    logger.info("ML-worker запущен")
    logger.info("Django API: %s", API_URL)
    logger.info("Папка видео: %s", MEDIA_ROOT)

    while True:
        video = None

        try:
            video = claim_video()

            if video is None:
                time.sleep(POLL_INTERVAL)
                continue

            video_id = video["id"]

            try:
                process_video(video)
                update_status(video_id, "completed")

                logger.info(
                    "Django: видео ID=%s отмечено как completed",
                    video_id,
                )

            except Exception as error:
                logger.exception(
                    "Ошибка обработки видео ID=%s",
                    video_id,
                )

                try:
                    update_status(
                        video_id,
                        "failed",
                        str(error),
                    )
                except Exception:
                    logger.exception(
                        "Не удалось обновить статус видео ID=%s",
                        video_id,
                    )

        except urllib.error.URLError as error:
            logger.error("Django API пока недоступен: %s", error)
            time.sleep(POLL_INTERVAL)

        except Exception:
            logger.exception("Ошибка worker")
            time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("ML-worker остановлен")
