# sigma-library-watch

Checks Sigma Coffee's [The Library](https://sigmacoffee.co.uk/collections/thelibrary) Atom feed
once a day and posts new items to a Discord channel via webhook. Runs on GitHub Actions.

## Setup

1. Create a Discord webhook (Channel → Edit Channel → Integrations → Webhooks).
2. Repo **Settings → Secrets and variables → Actions** → add secret `DISCORD_WEBHOOK_URL`.
3. Leave **Settings → Actions → General → Workflow permissions** at the default **Read repository
   contents** — the workflow grants itself `contents: write` for the one job that commits `seen.json`.
4. **Actions** tab → *Sigma Library watch* → **Run workflow**. The first run records existing
   items in `seen.json` without posting.

Optional: add a secret `SIGMA_REF_ID` (your LoyaltyLion referral ID, the `ll_ref_id` value from
your referral link) to append `?ll_ref_id=…` to posted links. If it's unset, links are posted as-is.

After that it runs daily at 09:00 UTC (edit the `cron` line in `.github/workflows/sigma.yml` to change).

## Run locally

```sh
DISCORD_WEBHOOK_URL='https://discord.com/api/webhooks/…' python3 sigma_watch.py
```

Delete `seen.json` to reset; the next run re-seeds without posting.
