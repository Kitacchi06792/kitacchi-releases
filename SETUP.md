# Kitacchi TL public release feed

Stable endpoint: https://kitacchi06792.github.io/kitacchi-releases/feed.xml

GitHub Pages must use **GitHub Actions** as its publishing source. The included workflow runs at :17 UTC hourly, on main-branch changes, and on manual dispatch. A failing fetch leaves the last good deployment intact.

To turn on the live feed, configure repository secret `PATREON_CREATOR_TOKEN` (Patreon creator access token with documented `campaigns.posts` access) and Actions variable `PATREON_CAMPAIGN_ID` (numeric ID for KitacchiTL). Paste the token only in the GitHub secret field. Never commit it or put it in the RSS. Rotate it if Patreon expires or revokes it. Source and deployment contain no chapter text or paid-post data.

1. Set `pilot_post_ids` to one verified public release from an allowed series. With no cutoff set, only those post IDs are eligible; no backfill occurs.
2. Run the workflow, validate the public XML, and verify that the full Patreon chapter is readable signed out.
3. Set `start_at` to the beginning of the approved new-release window in ISO 8601 (UTC) to pick up subsequent public chapters, without changing the endpoint. Leave the pilot ID in place if desired. Do not guess an older cutoff or enable more series without reviewing the resulting feed.
4. Send the permanent URL to Novel Updates once. Scanner acceptance isn't implied by XML validation.

Only numbered titles mapped in the generator are eligible. Initial allowed series are DPS and COPW. A post is eligible only when the official Patreon API reports `is_public: true`, supplies a published timestamp, and gives a matching canonical Patreon post URL. Locked previews and posts with unknown access are excluded. Changing a title or adding tracking parameters does not change the item ID. The feed keeps up to 100 releases.

Run locally with Python 3.11+: `python3 -m unittest -v` and `python3 feed.py`. The deployed site contains only public assets (not this README, source code, or configuration).
