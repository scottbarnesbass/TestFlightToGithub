#!/usr/bin/env python3
"""
TestFlightToGithub — sync TestFlight beta feedback to GitHub issues.

Usage:
  python testflight_to_github.py                          # uses config.yml
  python testflight_to_github.py --config myapp.yml
  python testflight_to_github.py --app-id 123 --repo owner/repo
"""

import argparse
import os
import subprocess
import sys
import warnings
from pathlib import Path

import requests
import yaml

warnings.filterwarnings("ignore")

ASC_BASE = "https://appstoreconnect.apple.com"
ASC_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def get_session_cookies(apple_id):
    """Run fastlane spaceauth and parse the session cookies from its output."""
    print(f"Authenticating with App Store Connect as {apple_id}...")
    result = subprocess.run(
        ["fastlane", "spaceauth", "-u", apple_id],
        text=True,
        capture_output=False,  # let it interact with the terminal for 2FA
    )
    if result.returncode != 0:
        print("fastlane spaceauth failed.")
        sys.exit(1)

    # fastlane writes the session to ~/.fastlane/spaceship/{apple_id}/cookie
    cookie_file = Path.home() / ".fastlane" / "spaceship" / apple_id / "cookie"
    if not cookie_file.exists():
        print(f"Cookie file not found at {cookie_file}")
        sys.exit(1)

    return parse_cookie_file(cookie_file)


def parse_cookie_file(cookie_file):
    """Parse fastlane's YAML cookie file into a requests-compatible dict."""
    with open(cookie_file) as f:
        content = f.read()

    cookies = {}
    # Each cookie is a YAML object with name/value fields
    import re
    blocks = re.split(r"- !ruby/object:HTTP::Cookie", content)
    for block in blocks[1:]:
        name_match = re.search(r"name:\s+(\S+)", block)
        value_match = re.search(r"value:\s+(.+)", block)
        if name_match and value_match:
            cookies[name_match.group(1)] = value_match.group(1).strip()
    return cookies


# ---------------------------------------------------------------------------
# App Store Connect API
# ---------------------------------------------------------------------------

def fetch_feedback(app_id, cookies):
    """Fetch all TestFlight feedback with screenshots for the given app."""
    resp = requests.get(
        f"{ASC_BASE}/iris/v1/betaFeedbacks",
        headers=ASC_HEADERS,
        cookies=cookies,
        params={
            "filter[build.app]": app_id,
            "include": "screenshots",
            "sort": "-timestamp",
            "limit": 100,
        },
    )
    resp.raise_for_status()
    data = resp.json()
    feedbacks = data.get("data", [])
    included = {item["id"]: item for item in data.get("included", [])}
    return feedbacks, included


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------

def gh(*args):
    result = subprocess.run(["gh"] + list(args), capture_output=True, text=True, check=True)
    return result.stdout.strip()


def get_current_repo():
    try:
        return gh("repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
    except subprocess.CalledProcessError:
        return None


def issue_exists(repo, title):
    result = subprocess.run(
        ["gh", "issue", "list", "--repo", repo, "--state", "all",
         "--search", title, "--json", "title", "-q", ".[].title"],
        capture_output=True, text=True,
    )
    return title in result.stdout


def issue_has_screenshot(repo, issue_number):
    result = subprocess.run(
        ["gh", "issue", "view", str(issue_number), "--repo", repo,
         "--json", "comments", "-q", ".comments[].body"],
        capture_output=True, text=True,
    )
    return "![Screenshot]" in result.stdout


def find_issue_number(repo, title):
    escaped = title.replace('"', '\\"')
    result = subprocess.run(
        ["gh", "issue", "list", "--repo", repo, "--state", "all",
         "--search", title, "--json", "number,title", "-q",
         f'.[] | select(.title == "{escaped}") | .number'],
        capture_output=True, text=True,
    )
    num = result.stdout.strip()
    return int(num) if num else None


def create_issue(repo, title, body):
    cmd = ["gh", "issue", "create", "--repo", repo, "--title", title, "--body", body]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 and "label" in result.stderr.lower():
        # Retry without label if label doesn't exist
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    elif result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, cmd, result.stderr)
    return result.stdout.strip()


def add_screenshot_comment(repo, issue_number, image_url):
    gh("issue", "comment", str(issue_number), "--repo", repo,
       "--body", f"![Screenshot]({image_url})")


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def make_title(comment):
    truncated = comment[:60]
    suffix = "..." if len(comment) > 60 else ""
    return f"TestFlight Feedback: {truncated}{suffix}"


def make_body(attrs, feedback_id):
    comment = attrs.get("comment") or "(no comment)"
    return "\n".join([
        f"**Device:** {attrs.get('deviceModel', 'Unknown')}",
        f"**OS:** {attrs.get('osVersion', '')}",
        f"**App Version:** {attrs.get('appVersion', '')}",
        f"**Timestamp:** {attrs.get('timestamp', '')}",
        f"**Feedback ID:** `{feedback_id}`",
        "",
        "**Comment:**",
        comment,
    ])


def get_screenshot_url(item, included):
    screenshot_refs = item.get("relationships", {}).get("screenshots", {}).get("data", [])
    if not screenshot_refs:
        return None
    screenshot_data = included.get(screenshot_refs[0]["id"])
    if not screenshot_data:
        return None
    assets = screenshot_data.get("attributes", {}).get("imageAssets", [])
    if not assets:
        return None
    original = next((a for a in assets if "original" in a["url"]), assets[-1])
    return original["url"]


def sync(app_id, repo, cookies):
    print(f"\nFetching TestFlight feedback for app {app_id}...")
    feedbacks, included = fetch_feedback(app_id, cookies)
    print(f"Found {len(feedbacks)} feedback items")

    if not feedbacks:
        print("Nothing to do.")
        return

    print(f"Syncing to {repo}\n")

    created = 0
    screenshots_added = 0
    skipped = 0

    for i, item in enumerate(feedbacks, 1):
        attrs = item.get("attributes", {})
        feedback_id = item["id"]
        comment = attrs.get("comment") or "(no comment)"
        title = make_title(comment)

        print(f"[{i}/{len(feedbacks)}] {title}")

        # Create issue if it doesn't exist
        if issue_exists(repo, title):
            print("  Issue exists")
            skipped += 1
        else:
            body = make_body(attrs, feedback_id)
            url = create_issue(repo, title, body)
            print(f"  Created {url}")
            created += 1

        # Add screenshot if not already there
        issue_number = find_issue_number(repo, title)
        if issue_number and not issue_has_screenshot(repo, issue_number):
            screenshot_url = get_screenshot_url(item, included)
            if screenshot_url:
                add_screenshot_comment(repo, issue_number, screenshot_url)
                print(f"  Screenshot added")
                screenshots_added += 1
            else:
                print(f"  No screenshot")

    print(f"\nDone. {created} created, {screenshots_added} screenshots added, {skipped} skipped.")


# ---------------------------------------------------------------------------
# Config + CLI
# ---------------------------------------------------------------------------

def load_config(config_path):
    path = Path(config_path).expanduser()
    if not path.exists():
        return {}
    with open(path) as f:
        return yaml.safe_load(f) or {}


def main():
    parser = argparse.ArgumentParser(
        description="Sync TestFlight beta feedback to GitHub issues."
    )
    parser.add_argument("--config", default="config.yml",
                        help="Path to config YAML file (default: config.yml)")
    parser.add_argument("--app-id", help="App Store Connect app ID")
    parser.add_argument("--key-id", help="App Store Connect API key ID")
    parser.add_argument("--issuer-id", help="App Store Connect issuer ID")
    parser.add_argument("--key-file", help="Path to .p8 private key file")
    parser.add_argument("--apple-id", help="Apple ID email for authentication")
    parser.add_argument("--repo", help="GitHub repo (owner/name)")
    args = parser.parse_args()

    config = load_config(args.config)
    asc = config.get("app_store_connect", {})
    gh_cfg = config.get("github", {})

    # CLI args override config
    app_id   = args.app_id    or asc.get("app_id")
    apple_id = args.apple_id  or asc.get("apple_id")
    repo     = args.repo      or gh_cfg.get("repo") or get_current_repo()

    if not app_id:
        print("Error: --app-id is required (or set app_store_connect.app_id in config.yml)")
        sys.exit(1)
    if not repo:
        print("Error: --repo is required (or set github.repo in config.yml)")
        sys.exit(1)
    if not apple_id:
        print("Error: --apple-id is required (or set app_store_connect.apple_id in config.yml)")
        sys.exit(1)

    cookies = get_session_cookies(apple_id)
    sync(app_id, repo, cookies)


if __name__ == "__main__":
    main()
