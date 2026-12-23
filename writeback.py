"""Applies one approved proposal to the CRM. This is the only file that writes to the CRM."""
import matcher
import store


class Refused(RuntimeError):
    """The CRM no longer looks the way it did when the proposal was made, or a rule blocks it."""


def approve(db, crm, pid):
    p = store.get(db, pid)
    if not p or p["status"] not in ("pending", "failed"):
        raise Refused("This proposal has already been decided.")
    try:
        _check(crm, p)
        _apply(db, crm, p)
    except Exception as e:
        store.set_fields(db, pid, status="failed", error=str(e))
        raise
    store.set_fields(db, pid, status="approved", error="", decided_at=store.now())


def reject(db, pid, reason=""):
    p = store.get(db, pid)
    if not p or p["status"] not in ("pending", "failed"):
        raise Refused("This proposal has already been decided.")
    if p["created_id"]:
        raise Refused(f'Account {p["created_id"]} was already created for this. Retry the approval to finish it.')
    store.set_fields(db, pid, status="rejected", reason=reason, decided_at=store.now())


def _check(crm, p):
    live = {i: crm.get(i) for i in p["snapshot"]}
    patches = {s["id"]: s["changes"] for s in p["steps"] if s["op"] == "patch"}
    for account_id, before in p["snapshot"].items():
        for field, old in before.items():
            # Only the account being changed must be untouched. An account that is merely referred to
            # (the surviving duplicate) may have been renamed or moved by an earlier approval.
            if account_id in patches and live[account_id][field] != old:
                raise Refused(f"{account_id} changed since this was proposed ({field} is now "
                              f"{live[account_id][field]!r}). Run the pipeline again.")
        if account_id not in patches and not matcher.is_open(live[account_id]):
            raise Refused(f"{account_id} is no longer an active account, so nothing should point to it.")
    # Second, independent check of the billing SOP against live figures.
    for account_id, changes in patches.items():
        if matcher.billing_locked(live[account_id]):
            if "parent_id" in changes:
                raise Refused("Billing SOP: this account has revenue and open AR, so its parent cannot change.")
            if "chow_current_account" in changes and len(changes) > 1:
                raise Refused("Billing SOP: only the CHOW link may be set on this account.")


def _apply(db, crm, p):
    new_id = p["created_id"]
    for step in p["steps"]:
        if step["op"] == "create":
            if not new_id:
                new_id = _find_existing(crm, step["changes"]) or crm.create(step["changes"])["account_id"]
                store.set_fields(db, p["id"], created_id=new_id)  # saved at once, so a retry cannot create twice
            _verify(crm, new_id, step["changes"])
        else:
            changes = {k: new_id if v == "$new" else v for k, v in step["changes"].items()}
            crm.update(step["id"], changes)
            _verify(crm, step["id"], changes)


def _find_existing(crm, body):
    """Covers a create that reached the CRM but whose reply was lost."""
    for a in crm.accounts():
        if (matcher.is_open(a) and a["parent_id"] == body["parent_id"]
                and matcher.same_address(body["billing_street"], body["billing_city"], body["billing_state"],
                                         body["billing_zip"], a)):
            return a["account_id"]
    return None


def _verify(crm, account_id, expected):
    live = crm.get(account_id)
    wrong = [k for k, v in expected.items() if live.get(k) != v]
    if wrong:
        raise RuntimeError(f"CRM accepted the write to {account_id} but did not store: {', '.join(wrong)}")
