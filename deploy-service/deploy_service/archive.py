"""Потоковый архив pg_dump -Fc. На диске только шифротекст, ключ хранится отдельно."""
from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CHUNK = 1024 * 1024
MAGIC = b"SRE1"


class ArchiveError(Exception):
    pass


def archive_key(data: Path, folder: Path, store) -> bytes:
    """Создаём ключ один раз. После утраты или подмены не начинаем новую цепочку копий."""
    path = data / "backup.key"
    fingerprint = store.kv_get("backup_key_hash")
    if not path.exists():
        if fingerprint or any(folder.glob("*.dump.enc")):
            raise ArchiveError("нет ключа архива, восстановите backup.key")
        data.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(secrets.token_bytes(32))
            f.flush()
            os.fsync(f.fileno())
    key = path.read_bytes()
    digest = hashlib.sha256(key).hexdigest()
    if len(key) != 32 or (fingerprint and digest != fingerprint):
        raise ArchiveError("неверный ключ архива")
    if not fingerprint:
        store.kv_set("backup_key_hash", digest)
    return key


def encrypt(src: BinaryIO, dest: Path, key: bytes, identity: str) -> None:
    """Порядок блоков и обязательный пустой блок в конце защищены тегами GCM."""
    cipher = AESGCM(key)
    prefix = os.urandom(8)
    with os.fdopen(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
        # Версия схемы и id остаются в архиве, даже если отдельно утрачена SQLite панели.
        header = identity.encode()
        f.write(MAGIC + prefix + len(header).to_bytes(2, "big") + header)
        index = 0
        while True:
            block = src.read(CHUNK)
            if not block and not index:
                raise ArchiveError("pg_dump не вернул данные")
            nonce = prefix + index.to_bytes(4, "big")
            f.write(len(block).to_bytes(4, "big"))
            f.write(cipher.encrypt(nonce, block, header))
            if not block:
                break
            index += 1
        f.flush()
        os.fsync(f.fileno())


def decrypt(src: Path, dest: BinaryIO, key: bytes, identity: str | None = None) -> None:
    cipher = AESGCM(key)
    with src.open("rb") as f:
        if f.read(4) != MAGIC:
            raise ArchiveError("неизвестный формат архива")
        prefix = f.read(8)
        header = f.read(int.from_bytes(f.read(2), "big"))
        if not header or (identity is not None and header != identity.encode()):
            raise ArchiveError("архив не соответствует записи в истории")
        index = 0
        while True:
            size = f.read(4)
            n = int.from_bytes(size, "big")
            if len(size) != 4 or n > CHUNK:
                raise ArchiveError("повреждён заголовок блока")
            try:
                block = cipher.decrypt(prefix + index.to_bytes(4, "big"), f.read(n + 16), header)
            except InvalidTag:
                raise ArchiveError("не удалось подтвердить целостность архива") from None
            if not block:
                if not index or f.read(1):
                    raise ArchiveError("неверное окончание архива")
                return
            dest.write(block)
            index += 1
