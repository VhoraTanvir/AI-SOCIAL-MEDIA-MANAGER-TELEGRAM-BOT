"""A fake of YouTube's resumable-upload endpoint following Google's documented protocol."""
import json
import re

import httpx


class FakeYouTube:
    def __init__(self, applied_privacy=None):
        self.received = bytearray()
        self.init_bodies, self.requests = [], []
        self.fail_next = []      # list of "503" | "drop" | "401" | "404" | "quota" consumed on chunk PUTs
        self.partial_once = None  # accept only N bytes of the next chunk, answer 308
        self.applied_privacy = applied_privacy
        self.total = None
        self.session = "https://upload.fake/session/abc"

    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append((req.method, str(req.url)))
        if req.method == "POST" and "upload/youtube/v3/videos" in str(req.url):
            if req.headers.get("authorization") == "Bearer expired":
                return httpx.Response(401, json={"error": {"errors": [{"reason": "authError"}]}})
            self.init_bodies.append(json.loads(req.content))
            self.total = int(req.headers["x-upload-content-length"])
            return httpx.Response(200, headers={"Location": self.session})
        if req.method == "PUT" and str(req.url) == self.session:
            cr = req.headers["content-range"]
            if cr.startswith("bytes */"):  # status query
                if self.total is not None and len(self.received) == self.total:
                    return httpx.Response(200, json=self._resource())
                return self._resume()
            if self.fail_next:
                kind = self.fail_next.pop(0)
                if kind == "503":
                    return httpx.Response(503)
                if kind == "drop":
                    raise httpx.ConnectError("dropped")
                if kind == "401":
                    return httpx.Response(401)
                if kind == "404":
                    return httpx.Response(404)
                if kind == "quota":
                    return httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
            start, end, total = map(int, re.match(r"bytes (\d+)-(\d+)/(\d+)", cr).groups())
            if start != len(self.received):
                return self._resume()  # out-of-order: tell client where we are
            data = req.content
            if self.partial_once is not None:
                data, self.partial_once = data[: self.partial_once], None
            self.received += data
            if len(self.received) == total:
                return httpx.Response(200, json=self._resource())
            return self._resume()
        return httpx.Response(404)

    def _resume(self):
        h = {"Range": f"bytes=0-{len(self.received) - 1}"} if self.received else {}
        return httpx.Response(308, headers=h)

    def _resource(self):
        return {"id": "VID123", "status": {"privacyStatus": self.applied_privacy or "private"}}
