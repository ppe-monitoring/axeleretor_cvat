
from pathlib import Path
import shutil

# Измени только этот путь на папку старого датасета
OLD_DATASET = Path("data/ppe_dataset")

NEW_DATASET = Path("data/Construction-PPE")
OUTPUT_DATASET = Path("data/PPE-Merged")

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

# Старый Roboflow: ID -> новый ID
OLD_MAPPING = {
    1: 4,  # Glove
    2: 0,  # Hardhat
    4: 5,  # NO-Glove
    5: 1,  # NO-Hardhat
    7: 3,  # NO-Safety Vest
    9: 2,  # Safety Vest
}

# Construction-PPE: ID -> новый ID
NEW_MAPPING = {
    0: 0,   # helmet
    6: 1,   # no_helmet
    2: 2,   # vest
    11: 3,  # no_vest
    1: 4,   # gloves
    8: 5,   # no_gloves
}

CLASS_NAMES = [
    "Hardhat",
    "NO-Hardhat",
    "Safety Vest",
    "NO-Safety Vest",
    "Glove",
    "NO-Glove",
]


def find_split(root, split):
    aliases = ["val", "valid"] if split == "val" else [split]

    for alias in aliases:
        # Формат Roboflow
        images = root / alias / "images"
        labels = root / alias / "labels"

        if images.is_dir() and labels.is_dir():
            return images, labels

        # Формат Construction-PPE
        images = root / "images" / alias
        labels = root / "labels" / alias

        if images.is_dir() and labels.is_dir():
            return images, labels

    return None


def merge_split(root, split, mapping, prefix):
    source = find_split(root, split)

    if source is None:
        print(f"  {prefix}: split {split} не найден — пропускаем")
        return 0, 0

    images_dir, labels_dir = source

    output_images = OUTPUT_DATASET / "images" / split
    output_labels = OUTPUT_DATASET / "labels" / split

    output_images.mkdir(parents=True, exist_ok=True)
    output_labels.mkdir(parents=True, exist_ok=True)

    image_count = 0
    object_count = 0

    images = [
        p for p in images_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    ]

    for image_path in images:
        label_path = labels_dir / f"{image_path.stem}.txt"

        new_stem = f"{prefix}_{image_path.stem}"

        shutil.copy2(
            image_path,
            output_images / f"{new_stem}{image_path.suffix.lower()}"
        )

        new_labels = []

        if label_path.exists():
            for line in label_path.read_text(
                encoding="utf-8"
            ).splitlines():

                parts = line.split()

                if len(parts) != 5:
                    continue

                try:
                    source_id = int(parts[0])
                except ValueError:
                    continue

                if source_id not in mapping:
                    continue

                target_id = mapping[source_id]

                new_labels.append(
                    f"{target_id} " + " ".join(parts[1:])
                )

        target_label = output_labels / f"{new_stem}.txt"
        target_label.write_text(
            "\n".join(new_labels),
            encoding="utf-8"
        )

        image_count += 1
        object_count += len(new_labels)

    print(
        f"  {prefix}: {image_count} изображений, "
        f"{object_count} целевых объектов"
    )

    return image_count, object_count


def main():
    if not OLD_DATASET.is_dir():
        raise FileNotFoundError(
            f"Не найдена папка старого датасета: {OLD_DATASET}\n"
            "Исправь OLD_DATASET в начале скрипта."
        )

    if not NEW_DATASET.is_dir():
        raise FileNotFoundError(
            f"Не найден Construction-PPE: {NEW_DATASET}"
        )

    if OUTPUT_DATASET.exists():
        raise FileExistsError(
            f"Папка {OUTPUT_DATASET} уже существует. "
            "Переименуй её или удали перед повторным запуском."
        )

    totals = {}

    for split in ["train", "val", "test"]:
        print(f"\n=== {split.upper()} ===")

        old_result = merge_split(
            OLD_DATASET, split, OLD_MAPPING, "old"
        )

        # Construction-PPE не содержит test
        new_result = merge_split(
            NEW_DATASET, split, NEW_MAPPING, "construction"
        )

        totals[split] = (
            old_result[0] + new_result[0],
            old_result[1] + new_result[1]
        )

    yaml_text = (
        f"path: {OUTPUT_DATASET.resolve().as_posix()}\n"
        "train: images/train\n"
        "val: images/val\n"
        "test: images/test\n"
        "nc: 6\n"
        "names:\n"
    )

    for i, name in enumerate(CLASS_NAMES):
        yaml_text += f"  {i}: {name}\n"

    (OUTPUT_DATASET / "data.yaml").write_text(
        yaml_text,
        encoding="utf-8"
    )

    print("\n=== ИТОГО ===")

    for split, (images, objects) in totals.items():
        print(f"{split}: {images} изображений, {objects} объектов")

    print(f"\nГотово: {OUTPUT_DATASET.resolve()}")
    print("Конфигурация: data/PPE-Merged/data.yaml")


if __name__ == "__main__":
    main()
