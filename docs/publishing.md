# Publishing the vault to mwolf.dev

The Obsidian knowledge vault (`~/repos/obsidian/knowledge-base/`, separate repo with its own CLAUDE.md) publishes selectively to a Quartz site via:

- **`vault-triage`** (`~/bin/`) — curses TUI for triaging unpublished notes into whitelist or blacklist
- **`vault-sync`** (`~/bin/`) — copies whitelisted notes to the quartz repo's `content/` dir, and uploads the media they reference to R2 instead (below)
- **Pre-push hook** (`git/hooks/quartz-sync-pre-push`) — runs `vault-sync` under `with-secrets cloudflare-mwolf-dev-workers` when pushing the vault, then commits and pushes the quartz repo; a failed upload aborts the push, and so does a Quartz checkout whose `quartz.config.ts` sets no `mediaBaseUrl`
- **`whitelist.json`** and **`blacklist.txt`** live in the vault repo (data, not tooling)

The quartz repo (`~/repos/obsidian/quartz-knowledge-base/`) deploys to the Cloudflare
Worker `mwolf-dev` on push to `v4` (`.github/workflows/deploy.yml`). The Worker serves
mwolf.dev and www.mwolf.dev, and that repo's `wrangler.jsonc` says how.

The site's images, videos, `.mp3` recordings and PDFs live in the R2 bucket `mwolf-dev-media` on max's
Cloudflare account, flat by file name, and the site links them at
`https://media.mwolf.dev/<file name>` (Quartz's `mediaBaseUrl`). The bucket is
reached only through that custom domain; its `r2.dev` URL is off. It was made
with two R2 API calls: `POST accounts/<id>/r2/buckets` (location hint `weur`),
then `POST .../r2/buckets/mwolf-dev-media/domains/custom`. It only grows: media
no note references any more stays. A file changed under the same name keeps its
URL, so Cloudflare's cache serves the old bytes for a few hours.
