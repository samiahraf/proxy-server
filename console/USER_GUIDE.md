# User Guide

Use ProxyFarm to review the health of your proxy inventory and retrieve recently verified endpoints. Only use networks and services you are authorized to access. Public proxies are untrusted: never send credentials, private data or sensitive traffic through them.

## 1. Confirm the connection

Check the status in the sidebar. **Demo mode** uses sample addresses and simulated results. **Connected** means the console has received server statistics. For a protected server, open Settings, enter the server key and choose Connect. See the [README](#readme) for installation.

## 2. Read the overview

- **Total proxies** counts all database records, including pending and retryable entries.
- **Alive proxies** passed HTTP verification at their last successful check. This includes non-US results.
- **Dead proxies** counts records marked dead, not every failed attempt. Alive and dead counts may not add up to the total.
- **Sources** counts configured feeds. A due feed is eligible to refresh, not necessarily offline.

Proxy activity compares total and alive counts over the selected period. Connected sessions collect snapshots while the console is open. Reloading clears this history. Protocol percentages count protocol assignments, so a multi-protocol proxy may appear in more than one category.

## 3. Find and export proxies

Open Proxy Pool. Choose Alive or Dead, then search by IP fragment or port. Filter alive results by protocol. Use the copy icon for a single address or Export to save the visible page as a text file, one address per line. Exported results reflect the database, not a new health check.

## 4. Verify a fresh batch

Open Live Grab. Choose a protocol and quantity, then select Grab proxies. The server tests candidates immediately and returns only those that pass. Fewer results than requested is normal. If none pass, broaden the protocol selection or review the latest checker job. Copy or download results before leaving the page.

## 5. Maintain the pool

Sources shows each feed's refresh interval and time until due. Run scheduler starts the scraper; it may skip feeds that are not due. Activity Log shows recent test batches and the latest job output. Run check starts a background recheck. Wait for the current job to finish before starting another.

## Troubleshooting

- **Demo mode on a real deployment:** open the address served by `console.py`, not the Vite preview. Confirm that `/api/stats` is routed to `web.py`.
- **Access denied:** reenter the exact key in Settings. A page reload clears it.
- **Empty pool:** verify the database path and confirm the initial collection, sync and check have finished.
- **Stale counts:** select Refresh. The server may cache statistics for three seconds. Check the scheduler and Activity Log if counts stay unchanged.
- **Copy failed:** use localhost or HTTPS and allow clipboard access, or export the current page instead.
