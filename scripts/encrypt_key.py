"""CLI tool untuk enkripsi private key ke Ethereum Keystore v3.

Cara pakai:
    python scripts/encrypt_key.py

    # Atau dengan file output custom:
    python scripts/encrypt_key.py --out my_keystore.json

    # Verifikasi keystore yang sudah ada:
    python scripts/encrypt_key.py --verify keystore.json
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

# Tambahkan root project ke sys.path agar src bisa diimport
sys.path.insert(0, str(Path(__file__).parent.parent))


def cmd_encrypt(args: argparse.Namespace) -> int:
    """Enkripsi private key ke keystore."""
    from src.infra.keystore import encrypt_key, get_wallet_address, save_keystore

    print("=" * 60)
    print("  ENKRIPSI PRIVATE KEY → ETHEREUM KEYSTORE V3")
    print("=" * 60)
    print()
    print("⚠️  PERINGATAN KEAMANAN:")
    print("   - Jangan jalankan ini di terminal yang di-record")
    print("   - Jangan bagikan file keystore.json")
    print("   - Simpan password di tempat aman (password manager)")
    print()

    # Input private key
    try:
        private_key = getpass.getpass("Masukkan private key (input tersembunyi): ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nDibatalkan.")
        return 1

    if not private_key:
        print("ERROR: private key tidak boleh kosong")
        return 1

    # Hapus 0x prefix jika ada
    pk_clean = private_key.lstrip("0x").lstrip("0X")
    if len(pk_clean) != 64:
        print(f"ERROR: Private key harus 64 karakter hex, got {len(pk_clean)}")
        return 1

    # Tampilkan address untuk verifikasi
    try:
        address = get_wallet_address(private_key)
        print(f"\nWallet address: {address}")
        print("Pastikan address di atas benar sebelum melanjutkan!")
        confirm = input("Lanjutkan? (yes/no): ").strip().lower()
        if confirm != "yes":
            print("Dibatalkan.")
            return 1
    except Exception as e:
        print(f"ERROR: Gagal derive address: {e}")
        return 1

    # Input password
    print()
    try:
        password = getpass.getpass("Masukkan password keystore: ")
        password2 = getpass.getpass("Konfirmasi password: ")
    except (EOFError, KeyboardInterrupt):
        print("\nDibatalkan.")
        return 1

    if password != password2:
        print("ERROR: Password tidak cocok")
        return 1

    if len(password) < 8:
        print("ERROR: Password minimal 8 karakter")
        return 1

    # Enkripsi
    print("\nMengenkripsi... (mungkin butuh beberapa detik)")
    try:
        keystore = encrypt_key(private_key, password)
    except Exception as e:
        print(f"ERROR: Enkripsi gagal: {e}")
        return 1

    # Simpan
    out_path = Path(args.out)
    try:
        save_keystore(keystore, out_path)
    except Exception as e:
        print(f"ERROR: Gagal simpan keystore: {e}")
        return 1

    print(f"\n✅ Keystore berhasil dibuat: {out_path}")
    print()
    print("Langkah selanjutnya:")
    print(f"  1. Tambahkan ke .env:")
    print(f"     KEYSTORE_FILE={out_path}")
    print(f"     KEYSTORE_PASSWORD=<password-kamu>  ← opsional, atau input saat startup")
    print(f"  2. Hapus PRIVATE_KEY dari .env")
    print(f"  3. JANGAN commit {out_path} ke git (sudah ada di .gitignore)")
    print()

    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """Verifikasi keystore dengan mencoba dekripsi."""
    from src.infra.keystore import decrypt_key, get_wallet_address, load_keystore

    ks_path = Path(args.verify)
    if not ks_path.exists():
        print(f"ERROR: File tidak ditemukan: {ks_path}")
        return 1

    print(f"Memverifikasi keystore: {ks_path}")

    # Load keystore
    try:
        keystore = load_keystore(ks_path)
    except Exception as e:
        print(f"ERROR: Gagal load keystore: {e}")
        return 1

    # Tampilkan info
    version = keystore.get("version", "unknown")
    address = keystore.get("address", "unknown")
    print(f"  Version:  {version}")
    print(f"  Address:  0x{address}")
    print()

    # Coba dekripsi
    try:
        password = getpass.getpass("Masukkan password untuk verifikasi: ")
    except (EOFError, KeyboardInterrupt):
        print("\nDibatalkan.")
        return 1

    try:
        pk = decrypt_key(keystore, password)
        derived_address = get_wallet_address(pk)
        print(f"\n✅ Dekripsi berhasil!")
        print(f"   Address: {derived_address}")

        # Verifikasi address cocok
        stored = keystore.get("address", "").lower().lstrip("0x")
        derived = derived_address.lower().lstrip("0x")
        if stored and stored != derived:
            print("⚠️  WARNING: Address di keystore tidak cocok dengan key yang didekripsi!")
            return 1
    except Exception as e:
        print(f"\n❌ Dekripsi gagal: {e}")
        return 1

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Tool enkripsi private key ke Ethereum Keystore v3",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Contoh:
  python scripts/encrypt_key.py                      # enkripsi ke keystore.json
  python scripts/encrypt_key.py --out wallet.json    # enkripsi ke file custom
  python scripts/encrypt_key.py --verify keystore.json  # verifikasi keystore
        """,
    )
    parser.add_argument(
        "--out",
        default="keystore.json",
        help="Path output keystore (default: keystore.json)",
    )
    parser.add_argument(
        "--verify",
        metavar="KEYSTORE_FILE",
        help="Verifikasi keystore yang sudah ada",
    )

    args = parser.parse_args()

    if args.verify:
        return cmd_verify(args)
    else:
        return cmd_encrypt(args)


if __name__ == "__main__":
    sys.exit(main())
