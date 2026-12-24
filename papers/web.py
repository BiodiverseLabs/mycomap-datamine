"""Cached, rate-limited GET requests. Every answer is kept on disk, so a rerun only asks for what is new."""
import gzip
import hashlib
import threading
import time
from pathlib import Path

import requests

AGENT = {"User-Agent": "mycomap-datamine"}
LIMITS = {"eutils.ncbi.nlm.nih.gov": 0.4, "www.ebi.ac.uk": 0.1, "api.openalex.org": 0.11, "api.crossref.org": 0.4, "semantic": 2.6, "ngdc.cncb.ac.cn": 2}  # seconds between requests to a host


class Web:
    def __init__(self, cache):
        self.cache = Path(cache)
        self.lock = threading.Lock()
        self.next = {}
        self.local = threading.local()

    def _wait(self, host):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next.get(host, 0))
            self.next[host] = at + LIMITS.get(host, 0.05)
        time.sleep(at - now)

    def get(self, url, params=None, kind="misc", ok_missing=(404,)):
        """Body as bytes, or None when the server says it does not exist."""
        full = requests.Request("GET", url, params=params).prepare().url
        path = self.cache / kind / (hashlib.sha1(full.encode()).hexdigest() + ".gz")
        if path.exists():
            body = gzip.decompress(path.read_bytes())
            return body or None
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
            self.local.session.headers.update(AGENT)
        for attempt in range(5):
            self._wait("semantic" if "search.semantic=" in full else full.split("/")[2])
            try:
                r = self.local.session.get(full, timeout=60)
            except requests.RequestException:
                time.sleep(2**attempt)
                continue
            if r.status_code == 200 or r.status_code in ok_missing:
                body = r.content if r.status_code == 200 else b""
                path.parent.mkdir(parents=True, exist_ok=True)
                part = path.with_suffix(f".{threading.get_ident()}.part")
                part.write_bytes(gzip.compress(body, 5))
                part.rename(path)
                return body or None
            if r.status_code == 400:
                raise RuntimeError(f"bad request {full}: {r.text[:300]}")
            asked = r.headers.get("Retry-After", "")
            time.sleep(min(int(asked), 90) if asked.isdigit() else 2**attempt)
        raise RuntimeError(f"no answer from {full}")
