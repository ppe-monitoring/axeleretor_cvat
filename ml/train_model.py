from ultralytics import YOLO

model = YOLO("yolov8n.pt")

model.train(
    data="data.yaml",
    epochs=50,
    imgsz=640,
    batch=16
)

from pathlib import Path

root = Path(r"C:/Users/Lenovo/PycharmProjects/axeleretor_cvat/ml/dataset")

for split in ["train", "valid", "test"]:
    images_path = root / split / "images"
    labels_path = root / split / "labels"

    images = list(images_path.glob("*")) if images_path.exists() else []
    labels = list(labels_path.glob("*.txt")) if labels_path.exists() else []

    print(f"{split}: image"
          f"s={len(images)}, labels={len(labels)}")