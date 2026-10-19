# -*- coding: utf-8 -*-
"""对象存储（EXT-01/02/03 的 L0 落点；生产为 MinIO，本地为文件系统适配）。

生产口径（技术方案 3.3.2、3.3.4、3.5.2）：MinIO 五桶，L0 开启**版本化**与**对象锁**，
按「域/项目/实体/版本」四级命名，写入后不可原地修改——只能新增版本。

本地没有 MinIO，本模块用文件系统实现同一套语义（DEV 适配）：
  * 版本化：同一 key 多次写入生成 v1/v2/…，旧版本置为只读并标 locked；
  * 对象锁：写入完成后文件只读，任何覆盖尝试被拒绝；
  * 幂等去重：同一 key 写入相同 sha256 的内容不产生新版本（EXT-01 验收③）；
  * 校验和索引：全库按 sha256 反查，供「重复导入提示已存在」使用。
生产替换为 MinIO 客户端时，只需实现同一套 `ObjectStore` 协议。
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol


class ObjectLocked(RuntimeError):
    """对象锁生效后拒绝写入（技术方案 3.5.2 原始性）。"""


@dataclass(frozen=True)
class ObjectRef:
    key: str
    version: int
    sha256: str
    size: int
    locked: bool
    created_at: str
    content_type: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


class ObjectStore(Protocol):  # pragma: no cover - 协议声明
    def put(self, key: str, data: bytes, *, content_type: str = "", lock: bool = True) -> ObjectRef: ...
    def get(self, key: str, version: int | None = None) -> bytes: ...
    def versions(self, key: str) -> list[ObjectRef]: ...
    def find_by_sha256(self, sha256: str) -> ObjectRef | None: ...


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


class FileSystemObjectStore:
    """DEV 适配：目录即桶，子目录即 key，`v<N>` 文件即版本。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._index = self.root / "_by_sha256.json"

    # ---------- 索引 ----------

    def _load_index(self) -> dict[str, dict]:
        if self._index.exists():
            return json.loads(self._index.read_text(encoding="utf-8"))
        return {}

    def _save_index(self, index: dict[str, dict]) -> None:
        self._index.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------- 路径 ----------

    def _key_dir(self, key: str) -> Path:
        safe = key.replace("\\", "/").strip("/")
        if ".." in safe.split("/"):
            raise ValueError(f"非法对象 key：{key}")
        return self.root / safe

    def _meta_path(self, key: str, version: int) -> Path:
        return self._key_dir(key) / f"v{version}.meta.json"

    # ---------- 协议实现 ----------

    def versions(self, key: str) -> list[ObjectRef]:
        directory = self._key_dir(key)
        if not directory.exists():
            return []
        refs = []
        for meta in sorted(directory.glob("v*.meta.json")):
            refs.append(ObjectRef(**json.loads(meta.read_text(encoding="utf-8"))))
        return sorted(refs, key=lambda r: r.version)

    def find_by_sha256(self, digest: str) -> ObjectRef | None:
        hit = self._load_index().get(digest)
        return ObjectRef(**hit) if hit else None

    def put(self, key: str, data: bytes, *, content_type: str = "", lock: bool = True) -> ObjectRef:
        digest = sha256_bytes(data)
        index = self._load_index()
        existing = index.get(digest)
        if existing and existing["key"] == key:
            # 同一 key 的同一内容重复写入：不产生新版本（幂等，EXT-01 验收③）
            ref = ObjectRef(**existing)
            self._assert_not_locked(key, ref.version)
            return ref

        directory = self._key_dir(key)
        directory.mkdir(parents=True, exist_ok=True)
        version = len(self.versions(key)) + 1
        blob = directory / f"v{version}"
        if blob.exists():
            raise ObjectLocked(f"对象锁生效，拒绝覆盖：{key} v{version}")
        blob.write_bytes(data)

        ref = ObjectRef(key=key, version=version, sha256=digest, size=len(data),
                        locked=lock, content_type=content_type,
                        created_at=datetime.now(timezone.utc).isoformat())
        self._meta_path(key, version).write_text(
            json.dumps(ref.as_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        if lock:
            os.chmod(blob, stat.S_IREAD)          # 对象锁：写完成即只读
        index[digest] = ref.as_dict()
        self._save_index(index)
        return ref

    def get(self, key: str, version: int | None = None) -> bytes:
        refs = self.versions(key)
        if not refs:
            raise FileNotFoundError(f"对象不存在：{key}")
        ref = refs[-1] if version is None else next(r for r in refs if r.version == version)
        return (self._key_dir(key) / f"v{ref.version}").read_bytes()

    def _assert_not_locked(self, key: str, version: int) -> None:
        meta = self._meta_path(key, version)
        if meta.exists() and json.loads(meta.read_text(encoding="utf-8"))["locked"]:
            return  # 幂等读：锁只拦覆盖写，不拦重复提交


_STORE: "ObjectStore | None" = None


def default_store() -> "ObjectStore":
    """进程内默认对象存储：API 层用它，避免各处 new 一个指向不同目录的实例。"""
    global _STORE
    if _STORE is None:
        _STORE = FileSystemObjectStore(Path(os.getenv("PMX_OBJECT_ROOT", ".data/objects")))
    return _STORE


def use_store(store: "ObjectStore") -> None:
    """测试与脚本用：把默认对象存储换成指定实例。"""
    global _STORE
    _STORE = store
