
from pathlib import Path
from collections import Counter

DATASET = Path("data/Construction-PPE")

classes = {
    0: "helmet",
    1: "gloves",
    2: "vest",
    3: "boots",
    4: "goggles",
    5: "Person",
    6: "no_helmet",
    7: "no_goggle",
    8: "no_gloves",
    9: "no_boots",
    10: "forklift",
    11: "no_vest",
}

image_extensions = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

for split in ["train", "val"]:
    images_dir = DATASET / "images" / split
    labels_dir = DATASET / "labels" / split

    print(f"\n========== {split.upper()} ==========")

    if not images_dir.exists() or not labels_dir.exists():
        print("ОШИБКА: Не найдены папки images или labels")
        continue

    images = [
        f for f in images_dir.iterdir()
        if f.suffix.lower() in image_extensions
    ]

    label_files = list(labels_dir.glob("*.txt"))
    counter = Counter()
    errors = 0

    for file in label_files:
        for line in file.read_text(
            encoding="utf-8"
        ).splitlines():

            parts = line.split()

            if not parts:
                continue

            try:
                class_id = int(parts[0])
                counter[class_id] += 1
            except (ValueError, IndexError):
                errors += 1

    image_stems = {f.stem for f in images}
    label_stems = {f.stem for f in label_files}

    print("Изображений:", len(images))
    print("Файлов разметки:", len(label_files))
    print("Изображений без файла разметки:",
          len(image_stems - label_stems))
    print("Файлов разметки без изображения:",
          len(label_stems - image_stems))

    print("\nКоличество объектов:")

    for class_id, name in classes.items():
        print(f"{name:15} : {counter[class_id]}")

    print("\nНеизвестные ID:", {
        k: v for k, v in counter.items()
        if k not in classes
    })

    print("Ошибок чтения строк:", errors)
