# airt-feeds

Weekly digest of new AI red-teaming attack techniques from public feeds. Sources: `feeds.yaml`. Procedure: `.claude/skills/airt-feeds/SKILL.md`. Fetching: `scripts/fetch.py`. Output: `digests/YYYY-Www.md` (ISO week) and `catalog.jsonl`, one tagged JSON line per technique and paper, read by airt-kit's `airt_context` filter; `state.json` holds the last run.

The cloud run can't read other GitHub repos, so `.github/workflows/prefetch.yml` fetches the `type: github` sources Mondays 05:30 UTC into `cache/github.json`.

## Scheduled task

Cloud scheduled task at claude.ai/code/routines on this repo:

- Cron: `0 6 * * 1` (Mondays 06:00 UTC)
- Prompt: `Run the airt-feeds skill and push to main.`
- Network: Limited, plus these allowed domains:

```
0din.ai adversa.ai blog.trailofbits.com buttondown.com deepmind.google embracethered.com export.arxiv.org feeds.feedburner.com genai.owasp.org hnrss.org incidentdatabase.ai openai.com portswigger.net pypi.org raw.githubusercontent.com rss.beehiiv.com security.googleblog.com simonwillison.net thehackernews.com unit42.paloaltonetworks.com www.knostic.ai www.lakera.ai www.microsoft.com zenity.io
```

A non-GitHub source added to `feeds.yaml` needs its host added here and in the task's allowed domains.

## Email

`.github/workflows/release-digest.yml` publishes each new digest as a GitHub release. Watch > Custom > Releases on this repo sends it by email.
