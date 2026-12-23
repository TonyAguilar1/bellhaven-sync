# Bellhaven sync

Compares the Bellhaven Senior Living website with the CRM each day, proposes corrections, and writes
only what a reviewer approves. Python 3.10+, no packages to install.

## Run it

1. Copy `.env.example` to `.env` and add your CRM token.
2. `python3 pipeline.py` scrapes, matches and fills the review queue. It never writes to the CRM.
3. `python3 app.py`, then open http://localhost:8000 to approve or reject.
4. `python3 -m unittest discover tests` runs the tests.

Daily schedule: [schedule/crontab.txt](schedule/crontab.txt).

## Files

| File | Job |
| --- | --- |
| `scraper.py` | Reads the directory, plus community links on the home and about pages |
| `matcher.py` | Matching rules and proposals. No network access |
| `store.py` | SQLite record of proposals and decisions |
| `writeback.py` | The only file that writes to the CRM. Rechecks live data and the billing SOP first |
| `app.py` | Review app, reachable from this computer only |

## Rules

- **Match:** same street address and state, plus same city or zip. If the CRM address is unusable, same name, city and state.
- **Duplicates:** keep the account already under Bellhaven, then the one matching the website's phone, then administrator, then revenue.
- **Billing SOP:** revenue history and open AR means the parent is never changed. A new account is created (or the
  new owner's existing one is used) and `chow_current_account` is set on the old account.
- **Not on the website:** set to Needs Review with a note, unless another operator has an account at the same address.
- **Re-runs:** each proposal has a fingerprint of its action and target values. Decided fingerprints are never reopened.
- **Bad scrapes:** the run stops if the directory count does not match, a page cannot be read, or locations drop by over 20%.
