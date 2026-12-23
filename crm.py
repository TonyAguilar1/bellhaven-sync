"""Thin client for the CRM API."""
import json
import urllib.error
import urllib.parse

import config
import net


class CRMError(RuntimeError):
    pass


class CRM:
    def _call(self, method, path, body=None):
        if not config.CRM_TOKEN:
            raise CRMError("CRM_TOKEN is not set. Copy .env.example to .env and add your token.")
        headers = {"Authorization": f"Bearer {config.CRM_TOKEN}", "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        try:
            out = json.loads(net.request(config.CRM_BASE + path, method, data, headers))
        except urllib.error.HTTPError as e:
            raise CRMError(f"{method} {path}: HTTP {e.code} {e.read().decode()[:300]}") from e
        except (OSError, ValueError) as e:
            raise CRMError(f"{method} {path}: {e}") from e
        return out

    def _all(self, path):
        rows, page = [], 1
        while True:
            out = self._call("GET", f"{path}?{urllib.parse.urlencode({'page': page, 'page_size': 50})}")
            rows += out["data"]
            if not out["data"] or len(rows) >= out["total"]:
                break
            page += 1
        if len(rows) != out["total"]:
            raise CRMError(f"{path}: expected {out['total']} rows, got {len(rows)}")
        return rows

    def accounts(self):
        return self._all("/accounts")

    def contacts(self):
        return self._all("/contacts")

    def get(self, account_id):
        out = self._call("GET", f"/accounts/{account_id}")
        return out.get("data", out)

    def update(self, account_id, changes):
        out = self._call("PATCH", f"/accounts/{account_id}", changes)
        return out.get("data", out)

    def create(self, body):
        out = self._call("POST", "/accounts", body)
        return out.get("data", out)
