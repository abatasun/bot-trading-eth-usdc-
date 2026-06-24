"""Keystore: enkripsi dan dekripsi private key Ethereum.

Mendukung dua mode:
1. Plain text (backward compat) — ambil langsung dari PRIVATE_KEY di .env
2. Encrypted keystore (direkomendasikan untuk live mode) — format kompatibel
   Ethereum keystore v3 (AES-128-CTR + scrypt KDF).

Cara pakai:
    from src.infra.keystore import load_private_key
    key = load_private_key(settings)   # otomatis pilih mode

Untuk enkripsi key baru, gunakan:
    python scripts/encrypt_key.py
"""

from __future__ import annotations

import getpass
import json
import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Versi keystore yang didukung
_SUPPORTED_VERSIONS = {3}


def _require_eth_account() -> None:
    """Pastikan eth-account tersedia (sudah ada di requirements.txt)."""
    try:
        import eth_account  # noqa: F401
    except ImportError as e:
        raise ImportError(
            "eth-account diperlukan untuk keystore. "
            "Pastikan requirements.txt sudah diinstall."
        ) from e


def encrypt_key(private_key: str, password: str) -> dict:
    """Enkripsi private key ke format Ethereum Keystore v3.

    Args:
        private_key: private key hex string (dengan atau tanpa prefix '0x')
        password: password untuk enkripsi

    Returns:
        dict berisi keystore JSON (kompatibel dengan Ethereum keystore v3)

    Raises:
        ValueError: jika private key format tidak valid
        ImportError: jika eth-account tidak terinstall
    """
    _require_eth_account()
    from eth_account import Account

    if not private_key:
        raise ValueError("private_key tidak boleh kosong")
    if not password:
        raise ValueError("password tidak boleh kosong")

    # Normalisasi key
    pk = private_key.strip()
    if pk.startswith("0x") or pk.startswith("0X"):
        pk = pk[2:]

    if len(pk) != 64:
        raise ValueError(f"Private key harus 64 karakter hex, got {len(pk)}")

    try:
        account = Account.from_key("0x" + pk)
        keystore = Account.encrypt(account.key, password)
        logger.info("Keystore dibuat untuk address: %s", account.address)
        return keystore
    except Exception as e:
        raise ValueError(f"Gagal enkripsi private key: {e}") from e


def decrypt_key(keystore: dict, password: str) -> str:
    """Dekripsi keystore v3 ke private key hex string.

    Args:
        keystore: dict keystore JSON
        password: password enkripsi

    Returns:
        private key hex string (tanpa '0x' prefix)

    Raises:
        ValueError: jika password salah atau keystore rusak
        ImportError: jika eth-account tidak terinstall
    """
    _require_eth_account()
    from eth_account import Account

    version = keystore.get("version")
    if version not in _SUPPORTED_VERSIONS:
        raise ValueError(
            f"Versi keystore tidak didukung: {version}. "
            f"Versi yang didukung: {_SUPPORTED_VERSIONS}"
        )

    try:
        private_key = Account.decrypt(keystore, password)
        # Kembalikan sebagai hex string tanpa prefix
        return private_key.hex() if isinstance(private_key, bytes) else str(private_key)
    except Exception as e:
        raise ValueError(f"Gagal dekripsi keystore (password salah?): {e}") from e


def save_keystore(keystore: dict, path: Path) -> None:
    """Simpan keystore dict ke file JSON.

    File akan dibuat dengan permission 600 (owner read/write only).

    Args:
        keystore: dict keystore dari encrypt_key()
        path: path tujuan (mis. Path("keystore.json"))
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(keystore, indent=2), encoding="utf-8")
    # Set permission 600 (Linux/Mac). Di Windows ini no-op tapi tidak error.
    try:
        os.chmod(path, 0o600)
    except (AttributeError, NotImplementedError):
        pass  # Windows — chmod tidak fully supported
    logger.info("Keystore tersimpan di: %s", path)


def load_keystore(path: Path) -> dict:
    """Load keystore dari file JSON.

    Args:
        path: path ke keystore.json

    Returns:
        dict keystore

    Raises:
        FileNotFoundError: jika file tidak ditemukan
        ValueError: jika file bukan JSON valid
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Keystore tidak ditemukan: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"File keystore bukan JSON valid ({path}): {e}") from e


def load_private_key(settings, *, keystore_password: Optional[str] = None) -> Optional[str]:
    """Load private key dari settings — otomatis pilih mode.

    Priority:
    1. KEYSTORE_FILE di settings → decrypt dengan password
    2. PRIVATE_KEY di settings → gunakan langsung (plain text)
    3. Return None jika tidak ada (paper mode)

    Password priority:
    1. Argument ``keystore_password``
    2. Environment variable KEYSTORE_PASSWORD
    3. Interactive prompt (jika terminal tersedia)

    Args:
        settings: Settings object (dari src.config)
        keystore_password: password opsional untuk keystore

    Returns:
        private key string, atau None jika paper mode
    """
    # Cek keystore file
    keystore_file = getattr(settings, "keystore_file", None)
    if keystore_file:
        ks_path = Path(keystore_file)
        if ks_path.exists():
            logger.info("Menggunakan keystore terenkripsi: %s", ks_path)

            # Ambil password
            password = (
                keystore_password
                or os.environ.get("KEYSTORE_PASSWORD")
                or getattr(settings, "keystore_password", None)
            )

            if not password:
                # Coba interactive prompt
                try:
                    password = getpass.getpass(
                        f"Masukkan password keystore ({ks_path.name}): "
                    )
                except (EOFError, KeyboardInterrupt):
                    raise RuntimeError(
                        "Password keystore diperlukan. Set KEYSTORE_PASSWORD di env "
                        "atau gunakan PRIVATE_KEY untuk plain text mode."
                    )

            keystore = load_keystore(ks_path)
            pk = decrypt_key(keystore, password)
            logger.info("Keystore berhasil didekripsi ✓")
            return pk
        else:
            logger.warning(
                "KEYSTORE_FILE dikonfigurasi (%s) tapi file tidak ditemukan. "
                "Jatuh ke PRIVATE_KEY plain text.",
                ks_path,
            )

    # Fallback ke plain text
    plain_key = getattr(settings, "private_key", None)
    if plain_key:
        logger.warning(
            "Menggunakan PRIVATE_KEY plain text. "
            "Pertimbangkan beralih ke keystore terenkripsi untuk live mode: "
            "python scripts/encrypt_key.py"
        )
        return plain_key

    # Paper mode
    logger.debug("Tidak ada private key dikonfigurasi — paper mode")
    return None


def get_wallet_address(private_key: str) -> str:
    """Dapatkan Ethereum address dari private key.

    Args:
        private_key: private key hex string

    Returns:
        checksum address string (mis. '0xAbCd...')
    """
    _require_eth_account()
    from eth_account import Account

    pk = private_key.strip()
    if not pk.startswith("0x"):
        pk = "0x" + pk
    return Account.from_key(pk).address
