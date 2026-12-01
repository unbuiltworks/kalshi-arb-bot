"""Sanitizer for PMUS sports-bot log lines.

- Drops whole kinds that are noise, other lanes, or account-private
  (heartbeat, COMBO_*, CRYPTO_*/crypto_*, MANUAL_ORDER_IDS, MANUAL_FILL_STUDY,
  XV_PAPER_* (paper), registry_read, reward_discovery, place_refused_submission_lock,
  container volume mount lines) and any line mentioning L5_LIVE_HB.
- Replaces venue order ids / client order ids / boot ids with a deterministic
  salted hash ("h_" + 16 hex of sha256(salt + id)). The salt is read from a file
  that is NOT committed, so hashes join within this dataset but cannot be reversed
  or matched against venue ids by anyone without the salt.
- Redacts URL fields and internal hostnames; renames the public intl asset id
  field "token" -> "intl_asset_id" (public CLOB asset id, not a credential).
"""
import hashlib, json, re

DROP_KINDS_PREFIX = ("COMBO_", "CRYPTO_", "crypto_", "XV_PAPER", "xv_paper")
DROP_KINDS = {"heartbeat", "MANUAL_ORDER_IDS", "MANUAL_FILL_STUDY", "registry_read",
              "reward_discovery", "place_refused_submission_lock", "ws_error_frame",
              "legacy_crypto_prefixes_ignored"}
CRYPTO_SLUG = re.compile(r"cpcsol|updown|btc-|eth-|sol-up", re.I)
OID_KEYS = re.compile(r"^(order_?id|orderId|client_?order_?id|clientOrderId|cl_?ord_?id|oid|id|boot_id|order_ids|ids)$")
OID_VAL = re.compile(r"^[0-9A-Z]{10,14}$")
OID_IN_TEXT = re.compile(r"\b[0-9A-Z]{12}\b")
URL = re.compile(r"https?://[^\s\"']+")
HOST = re.compile(r"[A-Za-z0-9.-]+\.railway\.internal(:\d+)?")
SECRET_KEYS = re.compile(r"(?i)(secret|password|passwd|api_?key|private_?key|signature|bearer|authorization|cookie|session_?token|access_?token|wallet|address|email|account_?id|user_?id)$")


def looks_oid(s):
    return bool(OID_VAL.match(s)) and sum(c.isdigit() for c in s) >= 2 and sum(c.isalpha() for c in s) >= 2


class Sanitizer:
    def __init__(self, salt):
        self.salt = salt
        self.ids = {}

    def h(self, s):
        if s is None or s == "":
            return s
        v = self.ids.get(s)
        if v is None:
            v = "h_" + hashlib.sha256((self.salt + str(s)).encode()).hexdigest()[:16]
            self.ids[s] = v
        return v

    def walk(self, x, key=None):
        if isinstance(x, dict):
            out = {}
            for k, v in x.items():
                nk = k
                if looks_oid(k):
                    nk = self.h(k)
                if k == "token" and isinstance(v, str) and v.isdigit():
                    out["intl_asset_id"] = v
                    continue
                if k in ("url", "rest_url", "ws_url", "endpoint_url") and isinstance(v, str):
                    out[nk] = "[redacted-url]"
                    continue
                if SECRET_KEYS.search(k) and isinstance(v, str) and v:
                    out[nk] = "[redacted]"
                    continue
                if OID_KEYS.match(k):
                    if isinstance(v, str):
                        strict = k not in ("id", "ids")
                        out[nk] = self.h(v) if (looks_oid(v) or (strict and v)) else v
                        continue
                    if isinstance(v, list):
                        out[nk] = [self.h(i) if isinstance(i, str) and looks_oid(i) else self.walk(i) for i in v]
                        continue
                out[nk] = self.walk(v, k)
            return out
        if isinstance(x, list):
            return [self.walk(i, key) for i in x]
        if isinstance(x, str):
            if looks_oid(x):
                return self.h(x)
            return self.text(x)
        return x

    def text(self, s):
        s = URL.sub("[redacted-url]", s)
        s = HOST.sub("[redacted-host]", s)
        return OID_IN_TEXT.sub(lambda m: self.h(m.group(0)) if looks_oid(m.group(0)) else m.group(0), s)

    def line(self, ts, msg):
        """Return a sanitized record (dict) or None to drop."""
        if "L5_LIVE_HB" in msg:
            return None
        if msg.startswith("Mounting volume"):
            return None
        sp = msg.find(" ")
        src, body = (msg[:sp], msg[sp + 1:]) if sp > 0 else (msg, "")
        if body[:1] in "{[":
            try:
                d = json.loads(body)
            except Exception:
                d = None
        else:
            d = None
        if d is None:
            if not body:
                return {"ts_log": ts, "src": "_text", "kind": "_text", "text": self.text(msg)}
            return {"ts_log": ts, "src": src, "kind": "_text", "text": self.text(body)[:4000]}
        if isinstance(d, list):
            return {"ts_log": ts, "src": src, "kind": src, "rows": self.walk(d)}
        kind = d.get("kind") or (src if src != "PMUS_TWO_SIDED" else "_nokind")
        if kind in DROP_KINDS or kind.startswith(DROP_KINDS_PREFIX):
            return None
        slug = d.get("slug")
        if isinstance(slug, str) and CRYPTO_SLUG.search(slug):
            return None
        if d.get("mode") == "crypto":
            return None
        if src == "PMUS_MICRO_PREVIEW":
            kind = "MICRO_PREVIEW"
            if isinstance(d.get("preview"), str):
                d["preview"] = self.text(d["preview"])
        rec = {"ts_log": ts, "src": src, "kind": kind}
        for k, v in self.walk(d).items():
            if k == "kind":
                continue
            rec[k] = v
        return rec
