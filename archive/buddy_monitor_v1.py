import csv
import time
from datetime import datetime, timezone
from pathlib import Path
import os

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
INTERVAL = 5
DURATION = 65
LOG_DIR = Path.home() / "FragTune" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

output = LOG_DIR / (
    "buddy_monitor_" +
    datetime.now().strftime("%Y%m%d_%H%M%S") + ".csv"
)

with output.open("w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow([
        "timestamp", "zone", "total_free_pages",
        "high_order_free_pages", "high_order_share_pct",
        "order_counts"
    ])

    end_time = time.monotonic() + DURATION
    while time.monotonic() < end_time:
        timestamp = datetime.now(timezone.utc).isoformat()

        for line in Path("/proc/buddyinfo").read_text().splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[2] != "zone":
                continue

            zone = parts[3]
            blocks = [int(x) for x in parts[4:]]

            total = sum(n * (2 ** order)
                        for order, n in enumerate(blocks))
            high = sum(n * (2 ** order)
                       for order, n in enumerate(blocks)
                       if order >= 4)
            share = 100 * high / total if total else 0

            writer.writerow([
                timestamp, zone, total, high,
                round(share, 2), " ".join(map(str, blocks))
            ])

        f.flush()
        time.sleep(INTERVAL)

print("Buddy samples saved to:", output)
