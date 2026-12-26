#!/usr/bin/env python3
"""WordPress Plugin Scraper - Fetch and store plugin data from WordPress.org API"""

import requests
import json
import argparse
from pathlib import Path
from typing import Dict, List, Any
from datetime import datetime

BASE_URL = "https://api.wordpress.org/plugins/info/1.2/"
OUTPUT_FILE = "plugins_data.json"


def fetch_plugins_page(page: int) -> Dict[str, Any]:
    """Fetch a single page of plugins from WordPress API."""
    params = {
        "action": "query_plugins",
        "request[browse]": "popular",
        "request[per_page]": "250",
        "request[fields][active_installs]": "1",
        "request[page]": str(page),
    }

    try:
        response = requests.get(BASE_URL, params=params, timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        print(f"Error fetching page {page}: {e}")
        return {}


def extract_plugin_data(plugin: Dict[str, Any]) -> Dict[str, Any]:
    """Extract relevant data from a plugin entry."""
    return {
        "name": plugin.get("name", ""),
        "slug": plugin.get("slug", ""),
        "active_installs": plugin.get("active_installs", 0),
        "download_link": plugin.get("download_link", ""),
        "description": plugin.get("short_description", ""),
        "author": plugin.get("author", ""),
        "version": plugin.get("version", ""),
        "last_updated": plugin.get("last_updated", ""),
    }


def load_existing_data() -> Dict[str, Dict[str, Any]]:
    """Load existing plugin data from JSON file."""
    if Path(OUTPUT_FILE).exists():
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("plugins", {})
        except (json.JSONDecodeError, IOError) as e:
            print(f"Warning: Could not load existing data: {e}")
    return {}


def save_plugins_data(plugins: Dict[str, Dict[str, Any]]) -> None:
    """Save plugin data to JSON file."""
    output_data = {
        "last_updated": datetime.now().isoformat(),
        "total_plugins": len(plugins),
        "plugins": plugins,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

    print(f"✓ Saved {len(plugins)} plugins to {OUTPUT_FILE}")


def scrape_plugins(min_active_installs: int) -> None:
    """Scrape all plugins with minimum active installs threshold."""
    print(f"Scraping WordPress plugins (min active installs: {min_active_installs:,})...")

    existing_plugins = load_existing_data()
    all_plugins = {}
    page = 1
    total_fetched = 0

    while True:
        print(f"Fetching page {page}...", end=" ", flush=True)
        data = fetch_plugins_page(page)

        if not data or "plugins" not in data:
            print("No more pages")
            break

        plugins = data.get("plugins", [])
        if not plugins:
            print("Empty page")
            break

        print(f"Found {len(plugins)} plugins")

        for plugin in plugins:
            active_installs = plugin.get("active_installs", 0)
            if active_installs >= min_active_installs:
                slug = plugin.get("slug", "")
                if slug:
                    all_plugins[slug] = extract_plugin_data(plugin)
                    total_fetched += 1

        page += 1

    # Merge with existing data (preserve old entries not in current fetch)
    merged_plugins = {**existing_plugins, **all_plugins}

    print(f"\nTotal new/updated plugins: {total_fetched}")
    print(f"Total plugins in database: {len(merged_plugins)}")

    save_plugins_data(merged_plugins)


def main():
    parser = argparse.ArgumentParser(
        description="Scrape WordPress plugin data from WordPress.org API"
    )
    parser.add_argument(
        "--active-installs",
        type=int,
        default=50000,
        help="Minimum active installs threshold (default: 50000)",
    )

    args = parser.parse_args()

    try:
        scrape_plugins(args.active_installs)
    except KeyboardInterrupt:
        print("\n\nInterrupted by user")
    except Exception as e:
        print(f"Error: {e}")
        raise


if __name__ == "__main__":
    main()
