"""原本の置き場に1つ足す。上書きしない。手で移す道具と、週1回の取得が使う。"""
import hashlib

# 分割して送るには上書きの権限が要る。足すだけの権限で動くように、1回で送る。
MAX_BYTES = 1024 * 1024 * 1024


def sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def put(box, name: str, body: bytes) -> str:
    """1つ送り、読み戻して中身が同じことを確かめる。送ったつもりで終わらせない。"""
    from azure.core.exceptions import HttpResponseError, ResourceExistsError

    if len(body) > MAX_BYTES:
        raise ValueError("1回で送れる大きさを超えた")
    digest = sha256(body)
    blob = box.get_blob_client(name)
    try:
        blob.upload_blob(body, overwrite=False, metadata={"sha256": digest})
        result = "uploaded"
    except HttpResponseError as exc:
        # 足すだけの権限では、既にある名前に403が返りうる。本当に権限が無いときは、読み戻しが落ちる。
        if not isinstance(exc, ResourceExistsError) and exc.status_code != 403:
            raise
        result = "already-there"
    h = hashlib.sha256()
    for chunk in blob.download_blob().chunks():
        h.update(chunk)
    if h.hexdigest() != digest:
        raise ValueError(f"読み戻した中身が違う: {name}")
    return result
