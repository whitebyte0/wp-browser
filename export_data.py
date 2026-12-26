#!/usr/bin/env python3
"""Export plugin research data to CSV for analysis"""

import sqlite3
import csv
import argparse
from pathlib import Path
from datetime import datetime

DB_FILE = "research.db"


def export_to_csv(output_file=None, tested_only=False, min_installs=0):
    """Export plugins to CSV file."""
    if output_file is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = f"plugins_export_{timestamp}.csv"

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    query = "SELECT * FROM plugins WHERE active_installs >= ?"
    params = [min_installs]

    if tested_only:
        query += " AND tested = 1"

    query += " ORDER BY active_installs DESC"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        print("No plugins to export")
        return

    # Findings counts come from the index rather than the plugins table.
    try:
        import findings as findings_index
        summary = findings_index.summary_by_slug()
    except Exception:
        summary = {}

    plugin_fields = [
        "slug",
        "name",
        "active_installs",
        "description",
        "author",
        "version",
        "last_updated",
        "tested",
        "test_date",
        "downloaded",
        "download_date",
        "vdp_status",
        "vdp_checked_date",
        "download_link",
    ]
    finding_fields = ["findings_total", "findings_worst"] + [
        f"findings_{c}" for c in findings_index.CATEGORIES
    ] if summary else []

    with open(output_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=plugin_fields + finding_fields)
        writer.writeheader()

        for row in rows:
            record = {k: row[k] for k in plugin_fields}
            if finding_fields:
                entry = summary.get(row["slug"]) or {}
                record["findings_total"] = entry.get("total", 0)
                record["findings_worst"] = entry.get("worst") or ""
                categories = entry.get("categories") or {}
                for category in findings_index.CATEGORIES:
                    record[f"findings_{category}"] = categories.get(category, 0)
            writer.writerow(record)

    print(f"✓ Exported {len(rows)} plugins to {output_file}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export plugin data to CSV")
    parser.add_argument("-o", "--output", help="Output CSV filename")
    parser.add_argument(
        "-t",
        "--tested-only",
        action="store_true",
        help="Export only tested plugins",
    )
    parser.add_argument(
        "-m",
        "--min-installs",
        type=int,
        default=0,
        help="Minimum active installs to export",
    )

    args = parser.parse_args()

    try:
        export_to_csv(
            output_file=args.output,
            tested_only=args.tested_only,
            min_installs=args.min_installs,
        )
    except Exception as e:
        print(f"Error: {e}")
        raise
