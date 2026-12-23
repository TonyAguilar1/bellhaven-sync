"""Daily job: scrape, match, queue proposals. Never writes to the CRM."""
import sys

import matcher
import scraper
import store
from crm import CRM


def run(db, crm, locations):
    last = store.last_run(db)
    if last and len(locations) < 0.8 * last["locations"]:
        raise RuntimeError(f"Only {len(locations)} locations scraped, down from {last['locations']}. "
                           "Stopping, because a broken scrape would look like closed facilities.")
    proposals, matches = matcher.build(locations, crm.accounts(), crm.contacts())
    return store.save_run(db, proposals, matches, len(locations))


if __name__ == "__main__":
    try:
        locations = scraper.scrape()
        counts = run(store.connect(), CRM(), locations)
    except Exception as e:
        sys.exit(f"{store.now()} FAILED: {e}")
    print(f"{store.now()} OK: {len(locations)} locations, " + ", ".join(f"{v} {k}" for k, v in counts.items()))
