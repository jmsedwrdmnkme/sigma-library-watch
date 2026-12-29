# sigma-library-watch

Checks Sigma Coffee's [The Library](https://sigmacoffee.co.uk/collections/thelibrary) Atom feed
once a day and posts new items to a Discord channel via webhook. Runs on GitHub Actions.

New items are grouped into one message, with a collapsed row per item showing its title and price
("from £x" when sizes differ). Click a row to expand it: a link to the product, its image, a short
excerpt of the description and the available options, whenever the feed includes them. A message
holds up to 10 items, with excerpts shortened to fit Discord's text limit; any more go into another.

<p align="center">
  <img src="docs/preview.png" alt="Example Discord post">
</p>

## Setup

1. Create a Discord webhook (Channel → Edit Channel → Integrations → Webhooks).
2. Repo **Settings → Secrets and variables → Actions** → add secret `DISCORD_WEBHOOK_URL`.
3. Leave **Settings → Actions → General → Workflow permissions** at the default **Read repository
   contents** — the workflow grants itself `contents: write` for the one job that commits `seen.json`.
4. **Actions** tab → *Sigma Library watch* → **Run workflow**. The first run records existing
   items in `seen.json` without posting.

Optional: add a secret `SIGMA_REF_ID` (the code after the last `/` in your referral link, e.g.
`24BD94juE` for `https://prz.io/24BD94juE`) to add a "Shop Sigma Coffee" link to
`https://prz.io/<SIGMA_REF_ID>` in each message. Product links are always posted as-is. If it's unset,
the referral link is left out.

After that it runs daily at 09:00 UTC (edit the `cron` line in `.github/workflows/sigma.yml` to change).

## Run locally

```sh
DISCORD_WEBHOOK_URL='https://discord.com/api/webhooks/…' python3 sigma_watch.py
```

Delete `seen.json` to reset; the next run re-seeds without posting.
