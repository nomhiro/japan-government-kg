"""置き場の代役。メモリの上だけにあり、ネットワークにもAzureにも出ない。"""
import hashlib
import json
import types

from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceNotFoundError

from jgkg import refresh


class Box:
    """足すことと読むことだけができる置き場。既にある名前には、決めた応答を返す。"""

    def __init__(self, status: int = 409):
        self.data: dict[str, bytes] = {}
        self.status = status
        self.lost_reply = False

    def list_blobs(self, name_starts_with: str = ""):
        return [types.SimpleNamespace(name=n) for n in sorted(self.data) if n.startswith(name_starts_with)]

    def get_blob_client(self, name):
        return Blob(self, name)

    def rows(self) -> list[dict]:
        return [json.loads(line) for n in sorted(self.data) for line in self.data[n].decode().splitlines()]


class Blob:
    def __init__(self, box, name):
        self.box, self.name = box, name

    def upload_blob(self, data, overwrite, metadata=None):
        assert overwrite is False
        if self.name in self.box.data:
            if self.box.status == 409:
                raise ResourceExistsError("exists")
            raise http_error(self.box.status)
        self.box.data[self.name] = bytes(data)
        if self.box.lost_reply:
            self.box.lost_reply = False
            raise ResourceExistsError("exists")

    def download_blob(self):
        if self.name not in self.box.data:
            raise ResourceNotFoundError("none")
        body = self.box.data[self.name]
        return types.SimpleNamespace(
            chunks=lambda: iter([body]),
            readall=lambda: body,
            properties=types.SimpleNamespace(etag=f'"{hashlib.md5(body).hexdigest()}"', version_id=None),
        )


def http_error(status: int) -> HttpResponseError:
    exc = HttpResponseError("secret-account-name")
    exc.status_code = status
    return exc


def raw_row(source: str, item: str, body: bytes, day: str, writer: str = "public-sources") -> dict:
    """原本1つの台帳の行。"""
    digest = hashlib.sha256(body).hexdigest()
    return {
        "source": source, "item": item, "sha256": digest, "byte_size": len(body),
        "fetched_on": day, "requested_url": "https://example.test/x", "http_status": 200,
        "etag": '"e"', "runner": writer, "blob": f"{source}/{digest}", "result": "uploaded",
    }


def ready_rows(day: str, tag: str = "", years: tuple[int, ...] = (2025, 2026), raw: Box | None = None) -> list[dict]:
    """版を作れるだけの台帳の行(法人番号、法令2つ、RSと `rs-set`)。

    `tag` を変えると中身が変わる。`raw` を渡すと、原本もそこに置く。
    """
    items = list(refresh.RAW_ITEMS.items()) + [("rs-system", item) for item in refresh.rs_items(years)]
    rows = []
    for source, item in items:
        body = f"PK {item} {tag}".encode()
        rows.append(raw_row(source, item, body, day, "rs-pc" if source == "rs-system" else "public-sources"))
        if raw is not None:
            raw.data[rows[-1]["blob"]] = body
    files = {
        r["item"]: {k: r[k] for k in ("sha256", "byte_size", "etag")} for r in rows if r["source"] == "rs-system"
    }
    rs_set = {"kind": "rs-set", "writer": "rs-pc", "fetched_on": day, "years": list(years), "files": files}
    return [*rows, rs_set]
