"""Links website locations to CRM accounts and proposes fixes.

Pure functions: data in, proposals out. Nothing here talks to the network or writes anything.

Matching rule, in order:
  1. Same street address and state, plus same city or zip.  (A building keeps its address
     when its name or owner changes, so this is the strongest signal.)
  2. Same name, city and state, when the CRM address is unusable or differs.
Anything weaker is shown to the reviewer as "considered and ruled out", never matched.
"""
import hashlib
import json
import re
from difflib import SequenceMatcher

import config

STREET_WORDS = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln", "boulevard": "blvd",
    "pike": "pk", "court": "ct", "place": "pl", "parkway": "pkwy", "highway": "hwy",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se", "saint": "st",
}
NAME_WORDS = {"rehab": "rehabilitation", "centre": "center"}
NAME_NOISE = {"the", "of", "at", "and"}
CARE = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Memory Support": "Memory Care",
    "Assisted Living": "Assisted Living",
    "Independent Living": "Independent Living",
}
# The website's About page says all of Harborview joined Bellhaven, but only "select" Cedar Trail
# communities did. Used only to break ties between otherwise equal duplicates.
FULLY_ACQUIRED = ("Harborview Care Group",)
SNAPSHOT_FIELDS = ("name", "parent_id", "status", "billing_street", "billing_city", "billing_state",
                   "billing_zip", "care_type", "lifetime_revenue", "outstanding_ar",
                   "chow_current_account", "duplicate_of_account")


# ---------- normalising ----------
def words(text):
    return re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("&", " and ")).split()


def norm_street(s):
    return " ".join(STREET_WORDS.get(w, w) for w in words(s))


def norm_name(s):
    s = " ".join(words(s)).replace("health care", "healthcare")
    return " ".join(NAME_WORDS.get(w, w) for w in s.split() if w not in NAME_NOISE)


def norm(s):
    return " ".join(words(s))


def digits(s):
    return re.sub(r"\D", "", s or "")


def is_parent(a):
    return a["name"].endswith("(Parent Account)")


def is_open(a):
    """Still in play: not retired, not already resolved as a duplicate or ownership change."""
    return (not is_parent(a) and a["status"] != "Inactive"
            and not a["chow_current_account"] and not a["duplicate_of_account"])


def billing_locked(a):
    """The SOP: revenue history AND open AR means the parent must never be changed."""
    return float(a["lifetime_revenue"] or 0) > 0 and float(a["outstanding_ar"] or 0) > 0


# ---------- matching ----------
def same_address(street, city, state, zip_, a):
    return (norm_street(street) == norm_street(a["billing_street"]) != ""
            and state == a["billing_state"]
            and (norm(city) == norm(a["billing_city"]) or zip_ == a["billing_zip"]))


def match_type(loc, a):
    if same_address(loc["street"], loc["city"], loc["state"], loc["zip"], a):
        return "address"
    if (norm_name(loc["name"]) == norm_name(a["name"]) and loc["state"] == a["billing_state"]
            and norm(loc["city"]) == norm(a["billing_city"])):
        return "name"
    return None


def near_misses(loc, accounts, matched_ids):
    out = []
    for a in accounts:
        if is_parent(a) or a["account_id"] in matched_ids:
            continue
        ratio = SequenceMatcher(None, norm_name(loc["name"]), norm_name(a["name"])).ratio()
        same_city = norm(loc["city"]) == norm(a["billing_city"]) and loc["state"] == a["billing_state"]
        if ratio >= 0.88 or same_city:
            out.append((ratio, a))
    return [a for _, a in sorted(out, key=lambda x: -x[0])[:3]]


def survivor_rank(loc, a, parent_id, admins):
    """Lowest sorts first, so it survives when several accounts describe one building."""
    return (
        a["parent_id"] != parent_id,                                  # already under Bellhaven
        billing_locked(a) and a["parent_id"] != parent_id,            # movable under the SOP
        not (digits(loc["phone"]) and digits(loc["phone"]) == digits(a["phone"])),
        loc["administrator"].lower() not in admins.get(a["account_id"], []),
        -float(a["lifetime_revenue"] or 0),
        not a["parent_name"].startswith(FULLY_ACQUIRED),
        a["account_id"],
    )


# ---------- building proposals ----------
def describe(a):
    return (f'{a["name"]} ({a["account_id"]}) · {a["billing_street"] or "no street"}, {a["billing_city"]}, '
            f'{a["billing_state"]} {a["billing_zip"]} · parent: {a["parent_name"] or "none"} · '
            f'revenue ${a["lifetime_revenue"]:,} · AR ${a["outstanding_ar"]:,}')


def add_note(a, text):
    return f'{a["note"]}\n{text}'.strip() if a["note"] else text


def proposal(kind, title, confidence, group, evidence, steps, accounts):
    # The fingerprint is what "already decided" means: same action, same target values.
    # Note wording is left out so rewording a note never brings a decided item back.
    core = [kind, [[s["op"], s.get("id"), {k: v for k, v in s["changes"].items() if k != "note"}]
                   for s in steps]]
    return {
        "fingerprint": hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16],
        "kind": kind, "title": title, "confidence": confidence, "group": group,
        "evidence": evidence, "steps": steps,
        "snapshot": {a["account_id"]: {f: a[f] for f in SNAPSHOT_FIELDS} for a in accounts},
    }


def match_evidence(loc, a, how, admins):
    ev = [f'Website: {loc["name"]} · {loc["street"]}, {loc["city"]}, {loc["state"]} {loc["zip"]} · {loc["url"]}',
          f"CRM: {describe(a)}",
          "Same street address" if how == "address" else "Same name and city, but the street address differs"]
    if digits(loc["phone"]) and digits(loc["phone"]) == digits(a["phone"]):
        ev.append(f'Same phone number: {loc["phone"]}')
    if loc["administrator"].lower() in admins.get(a["account_id"], []):
        ev.append(f'Website administrator {loc["administrator"]} is an active CRM contact on this account')
    if not loc["in_directory"]:
        ev.append("Announced on the website home page but missing from the community directory")
    return ev


def care_type(loc):
    return next((CARE[c] for c in loc["care"] if c in CARE), "")


def field_fixes(loc, a, how):
    """Returns (important fixes, cosmetic fixes)."""
    fixes, cosmetic = {}, {}
    if norm_name(loc["name"]) != norm_name(a["name"]):
        fixes["name"] = loc["name"]
    elif norm(loc["name"]) != norm(a["name"]):
        cosmetic["name"] = loc["name"]
    if how == "name":
        fixes["billing_street"] = loc["street"]
    if norm(loc["city"]) != norm(a["billing_city"]):
        fixes["billing_city"] = loc["city"]
    if loc["zip"] != a["billing_zip"]:
        fixes["billing_zip"] = loc["zip"]
    offered = [CARE[c] for c in loc["care"] if c in CARE]
    if offered and a["care_type"] not in offered:
        fixes["care_type"] = offered[0]
    return fixes, cosmetic


def new_account(loc, parent_id, note):
    return {"name": loc["name"], "parent_id": parent_id, "billing_street": loc["street"],
            "billing_city": loc["city"], "billing_state": loc["state"], "billing_zip": loc["zip"],
            "care_type": care_type(loc), "status": "Active", "phone": loc["phone"], "note": note}


def build(locations, accounts, contacts):
    """Returns (proposals, matches)."""
    parents = [a for a in accounts if a["name"] == config.PARENT_NAME]
    if len(parents) != 1:
        raise ValueError(f"expected one account named {config.PARENT_NAME!r}, found {len(parents)}")
    parent = parents[0]
    pid = parent["account_id"]
    admins = {}
    for c in contacts:
        if c["is_active"]:
            admins.setdefault(c["account_id"], []).append(c["name"].lower())

    open_accounts = [a for a in accounts if is_open(a)]
    proposals, matches, claimed = [], [], set()

    for loc in locations:
        found = [(match_type(loc, a), a) for a in open_accounts if a["account_id"] not in claimed]
        found = sorted([(h, a) for h, a in found if h],
                       key=lambda x: survivor_rank(loc, x[1], pid, admins))
        claimed |= {a["account_id"] for _, a in found}
        group = loc["name"]

        if not found:
            ev = [f'Website: {loc["name"]} · {loc["street"]}, {loc["city"]}, {loc["state"]} {loc["zip"]} · {loc["url"]}',
                  "No open CRM account has this address, or this name in this city"]
            ev += [f"Considered and ruled out (different address): {describe(a)}"
                   for a in near_misses(loc, accounts, set())]
            proposals.append(proposal(
                "create", f'Create account for {loc["name"]}', "high", group, ev,
                [{"op": "create", "changes": new_account(
                    loc, pid, f'Created from the Bellhaven website listing: {loc["url"]}')}], []))
            matches.append({"location": loc["name"], "account": "", "result": "No CRM account"})
            continue

        how, best = found[0]
        ev = match_evidence(loc, best, how, admins)
        wrong_parent = best["parent_id"] != pid
        old_parent = best["parent_name"] or "no parent"
        fixes, cosmetic = field_fixes(loc, best, how)
        confidence = "high" if how == "address" or len(ev) > 3 else "medium"

        if wrong_parent and billing_locked(best):
            ev.append(f'Billing SOP applies: revenue ${best["lifetime_revenue"]:,} and open AR '
                      f'${best["outstanding_ar"]:,}, so the old account keeps its parent and is only linked')
            proposals.append(proposal(
                "chow", f'Change of ownership: new account for {loc["name"]}', confidence, group, ev,
                [{"op": "create", "changes": new_account(
                    loc, pid, f'Change of ownership from {old_parent}. '
                              f'Billing history stays on {best["account_id"]}.')},
                 {"op": "patch", "id": best["account_id"], "changes": {"chow_current_account": "$new"}}],
                [best]))
            matches.append({"location": loc["name"], "account": best["account_id"], "result": "Change of ownership"})
            continue  # any other accounts here are compared with the new account on the next run

        others = [a for _, a in found[1:]]
        if wrong_parent:
            if others:
                confidence = "medium"
                ev.append("Several accounts share this address and none is under Bellhaven. This one was kept because "
                          "of its phone, contacts, revenue or previous parent; the others are proposed as duplicates")
            ev.append(f'Billing SOP check: revenue ${best["lifetime_revenue"]:,}, AR ${best["outstanding_ar"]:,}, '
                      "so the parent can be changed directly")
            changes = {"parent_id": pid, **fixes, **cosmetic}
            changes["note"] = add_note(best, f'Moved from {old_parent} to Bellhaven. Source: {loc["url"]}')
            proposals.append(proposal("reparent", f'Move {best["name"]} under Bellhaven', confidence, group, ev,
                                      [{"op": "patch", "id": best["account_id"], "changes": changes}], [best]))
        elif fixes:
            changes = {**fixes, **cosmetic}
            if "name" in fixes:
                changes["note"] = add_note(best, f'Renamed from "{best["name"]}". Source: {loc["url"]}')
            proposals.append(proposal("fix", f'Update {best["name"]}', confidence, group, ev,
                                      [{"op": "patch", "id": best["account_id"], "changes": changes}], [best]))
        elif cosmetic:
            ev.append("Only the wording differs. Optional tidy-up, not needed for the match")
            proposals.append(proposal("cosmetic", f'Tidy the name of {best["name"]}', "low", group, ev,
                                      [{"op": "patch", "id": best["account_id"], "changes": cosmetic}], [best]))
        matches.append({"location": loc["name"], "account": best["account_id"],
                        "result": "Needs a fix" if wrong_parent or fixes else "Confident match"})

        for dup in others:
            proposals.append(duplicate_proposal(dup, best, group, "Website lists one community at this address",
                                                "medium" if wrong_parent else "high"))

    # Accounts still under Bellhaven that no website location claimed.
    for a in open_accounts:
        if a["parent_id"] != pid or a["account_id"] in claimed or a["status"] == "Needs Review":
            continue
        ev = [f"CRM: {describe(a)}",
              f"None of the {len(locations)} website locations has this address, or this name in this city"]
        successors = [b for b in open_accounts if b["parent_id"] not in ("", pid) and same_address(
            a["billing_street"], a["billing_city"], a["billing_state"], a["billing_zip"], b)]
        if len(successors) == 1:
            new = successors[0]
            ev.append(f"Another operator has an account at the same address: {describe(new)}")
            proposals.append(successor_proposal(a, new, ev))
        else:
            ev.append("No account at the same address points to a new owner, so it may be sold or closed. "
                      "The parent is left alone until someone confirms")
            note = "No longer listed on the Bellhaven website. Confirm whether it was sold or closed, and the new owner."
            proposals.append(proposal(
                "missing", f'Flag {a["name"]} for review', "medium", a["name"], ev,
                [{"op": "patch", "id": a["account_id"],
                  "changes": {"status": "Needs Review", "note": add_note(a, note)}}], [a]))
        matches.append({"location": "(not on website)", "account": a["account_id"], "result": a["name"]})
    return proposals, matches


def duplicate_proposal(dup, keep, group, why, confidence):
    ev = [why, f"Keep: {describe(keep)}", f"Duplicate: {describe(dup)}"]
    if billing_locked(dup) and dup["parent_id"] != keep["parent_id"]:
        ev.append("Billing SOP applies to the older account, so it is only linked to the current one")
        steps = [{"op": "patch", "id": dup["account_id"], "changes": {"chow_current_account": keep["account_id"]}}]
        return proposal("chow", f'Link {dup["name"]} to the current account', confidence, group, ev, steps, [dup, keep])
    changes = {"status": "Inactive", "duplicate_of_account": keep["account_id"],
               "note": add_note(dup, f'Duplicate of {keep["account_id"]} (same address).')}
    return proposal("duplicate", f'Mark {dup["name"]} as a duplicate', confidence, group, ev,
                    [{"op": "patch", "id": dup["account_id"], "changes": changes}], [dup, keep])


def successor_proposal(old, new, ev):
    if billing_locked(old):
        ev.append(f'Billing SOP applies: revenue ${old["lifetime_revenue"]:,} and open AR ${old["outstanding_ar"]:,}, '
                  "so the old account keeps its parent. The new owner's account already exists, so none is created")
        steps = [{"op": "patch", "id": old["account_id"], "changes": {"chow_current_account": new["account_id"]}}]
        return proposal("chow", f'Link {old["name"]} to its new owner', "high", old["name"], ev, steps, [old, new])
    changes = {"status": "Inactive", "duplicate_of_account": new["account_id"],
               "note": add_note(old, f'Left Bellhaven. Current account is {new["account_id"]}.')}
    return proposal("duplicate", f'Retire {old["name"]}, now run by another operator', "medium", old["name"], ev,
                    [{"op": "patch", "id": old["account_id"], "changes": changes}], [old, new])
