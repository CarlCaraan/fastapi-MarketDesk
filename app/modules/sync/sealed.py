"""The encrypted files of MarketMind: `MMND`, the format number, the salt, the nonce, then the sealed ZIP.

Format 1 is Argon2id and XChaCha20-Poly1305, as in rust/core/src/backup.rs.
"""
from dataclasses import dataclass, field
from io import BytesIO
import os
import zipfile
import zlib

from argon2.low_level import Type, hash_secret_raw
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_decrypt as open_sealed
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_encrypt as seal
from nacl.exceptions import CryptoError

START = b'MMND\x01'
SALT, NONCE, TAG = 16, 24, 16
HEADER = len(START) + SALT + NONCE
# Far more than years of records with pictures. A bigger one is something else.
MAX_FILE = 100 * 1024**2


class NotAFile(Exception):
    """Not a whole file of MarketMind or MarketDesk, or its contents are damaged."""


class NeedsNewerApp(Exception):
    """A newer app made this file."""


class WrongPassword(Exception):
    """Another password, or a changed file. Nobody can tell those two apart."""


@dataclass(frozen=True)
class Key:
    salt: bytes
    key: bytes = field(repr=False)


def new_key(password: str) -> Key:
    return _derive(password, os.urandom(SALT))


def key_of(file: bytes, password: str) -> Key:
    """The key of a file from another device, if the password is right."""
    key = _derive(password, _salt_of(file))
    decrypt(file, key)
    return key


def encrypt(plain: bytes, key: Key) -> bytes:
    nonce = os.urandom(NONCE)
    header = START + key.salt + nonce
    return header + seal(plain, header, nonce, key.key)


def decrypt(file: bytes, key: Key) -> bytes:
    if _salt_of(file) != key.salt:
        raise WrongPassword
    header = file[:HEADER]
    try:
        return open_sealed(file[HEADER:], header, header[-NONCE:], key.key)
    except CryptoError:
        raise WrongPassword from None


def pack(files: dict[str, bytes]) -> bytes:
    with BytesIO() as output:
        with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        return output.getvalue()


def unpack(data: bytes) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_FILE:
                raise NotAFile
            return {item.filename: archive.read(item) for item in archive.infolist()}
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
        raise NotAFile from None


def _salt_of(file: bytes) -> bytes:
    if len(file) < HEADER + TAG or not file.startswith(START[:4]):
        raise NotAFile
    if file[:len(START)] != START:
        raise NeedsNewerApp
    return file[len(START):len(START) + SALT]


def _derive(password: str, salt: bytes) -> Key:
    return Key(salt=salt, key=hash_secret_raw(password.encode(), salt, time_cost=3, memory_cost=64 * 1024,
                                            parallelism=4, hash_len=32, type=Type.ID))
