# TestFlightToGithub

Syncs TestFlight beta feedback (including screenshots) to GitHub issues.

## Requirements

- Python 3.9+
- [Fastlane](https://fastlane.tools) (`brew install fastlane`)
- [GitHub CLI](https://cli.github.com) (`brew install gh`), authenticated via `gh auth login`

```bash
pip install -r requirements.txt
```

## Setup

Copy the example config and fill in your values:

```bash
cp config.example.yml config.yml
```

```yaml
app_store_connect:
  app_id: "1234567890"       # Found in App Store Connect > App Information
  apple_id: "you@example.com"

github:
  repo: "owner/repo-name"
```

> The script uses `fastlane spaceauth` for authentication, so you'll need your Apple ID and will be prompted for 2FA on each run.

## Usage

Run with config file:

```bash
python testflight_to_github.py
```

Override config with CLI args (useful for different apps):

```bash
python testflight_to_github.py --app-id 9876543210 --repo myorg/another-app --apple-id you@example.com
```

Point to a different config file:

```bash
python testflight_to_github.py --config ~/myapp/config.yml
```

### All options

| Argument | Description |
|---|---|
| `--config` | Path to config YAML (default: `config.yml`) |
| `--app-id` | App Store Connect app ID |
| `--apple-id` | Apple ID for authentication |
| `--repo` | GitHub repo as `owner/name` |

## Notes

- **Idempotent** — re-running won't create duplicate issues or duplicate screenshot comments.
- **Screenshots** are embedded as signed Apple CDN URLs (valid ~1 week from when feedback was submitted).
- If run from inside a GitHub repo directory, `--repo` can be omitted and it will be detected automatically.
