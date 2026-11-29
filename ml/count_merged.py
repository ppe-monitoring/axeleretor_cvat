
from pathlib import Path
from collections import Counter

root = Path("data/PPE-Merged/labels")

names = [
    "Hardhat",
    "NO-Hardhat",
    "Safety Vest",
    "NO-Safety Vest",
    "Glove",
    "NO-Glove",
]

for split in ["train", "val", "test"]:
    counts = Counter()

    folder = root / split

    for file in folder.glob("*.txt"):
        for line in file.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if parts:
                try:
                    class_id = int(parts[0])
                    if 0 <= class_id < len(names):
                        counts[class_id] += 1
                except ValueError:
                    pass

    print(f"\n===== {split.upper()} =====")

    for i, name in enumerate(names):
        print(f"{name:15} {counts[i]:5}")

    print(f"{'TOTAL':15} {sum(counts.values()):5}")

