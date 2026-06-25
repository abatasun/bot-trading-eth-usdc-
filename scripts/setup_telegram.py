"""Interactive Telegram setup: prompt token & chat_id, test, lalu update .env.

Cara pakai:
    python scripts\\setup_telegram.py

Script akan:
1. Tampilkan instruksi cara dapat token dari @BotFather
2. Tampilkan instruksi cara dapat chat_id dari @userinfobot
3. Tanya kedua nilai (input dari keyboard)
4. Test kirim pesan ke chat_id Anda untuk verifikasi
5. Kalau test sukses, tulis ke .env (preserve setting lain)
6. Kalau gagal, beri tahu di mana letak masalahnya tanpa menulis ke .env
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def _print_header() -> None:
    print()
    print("=" * 60)
    print(" TELEGRAM NOTIFICATION SETUP — SWING ACCUMULATOR")
    print("=" * 60)
    print()
    print("Sebelum mulai, lakukan 3 hal di Telegram:")
    print()
    print("  1. Cari @BotFather, kirim /newbot, ikuti instruksi.")
    print("     Catat TOKEN yang diberikan (mis. 8123:AAxxxxxxxx).")
    print()
    print("  2. Cari @userinfobot, kirim /start.")
    print("     Catat ID Anda (mis. 123456789).")
    print()
    print("  3. Buka chat ke bot Anda (yang dibuat di step 1),")
    print("     klik START atau kirim /start. WAJIB — tanpa ini")
    print("     bot tidak bisa kirim pesan ke Anda.")
    print()
    print("-" * 60)


def _prompt_token() -> str:
    while True:
        token = input("Telegram BOT TOKEN: ").strip()
        if not token:
            print("  Token kosong. Coba lagi (atau Ctrl+C untuk batal).")
            continue
        # Basic format check: <numeric>:<alphanumeric_with_underscore_dash>
        if not re.match(r"^\d{6,}:[A-Za-z0-9_-]{20,}$", token):
            print("  Format token tampak tidak valid (harus seperti '8123:AAxxx...').")
            ans = input("  Tetap pakai? (y/N): ").strip().lower()
            if ans != "y":
                continue
        return token


def _prompt_chat_id() -> str:
    while True:
        chat = input("Telegram CHAT ID (numeric): ").strip()
        if not chat:
            print("  Kosong. Coba lagi.")
            continue
        if not re.match(r"^-?\d+$", chat):
            print("  Chat ID harus angka (boleh negatif untuk group).")
            continue
        return chat


def _test_send(token: str, chat_id: str) -> tuple[bool, str]:
    """Test send pesan ke Telegram. Return (success, message)."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urlencode({
        "chat_id": chat_id,
        "text": "✓ Setup Telegram swing-accumulator BERHASIL!\n"
                "Bot akan mengirim notifikasi BUY/SELL/error ke chat ini.",
    }).encode("utf-8")
    req = Request(url, data=payload, method="POST")
    try:
        with urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if '"ok":true' in body:
                return True, "OK"
            return False, body
    except HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return False, f"HTTP {e.code}: {body or e.reason}"
    except URLError as e:
        return False, f"Network error: {e.reason}"
    except Exception as e:
        return False, f"Unexpected error: {e}"


def _read_env() -> list[str]:
    if not ENV_FILE.exists():
        return []
    return ENV_FILE.read_text(encoding="utf-8").splitlines()


def _update_env(lines: list[str], updates: dict[str, str]) -> list[str]:
    """Update existing keys in-place; append missing keys."""
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        stripped = line.strip()
        # Preserve comments and blank lines
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        if "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    # Append keys not seen
    missing = [k for k in updates if k not in seen]
    if missing:
        if out and out[-1].strip():
            out.append("")  # blank separator
        out.append("# Telegram (added by setup_telegram.py)")
        for k in missing:
            out.append(f"{k}={updates[k]}")
    return out


def _write_env(lines: list[str]) -> None:
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _interpret_telegram_error(body: str) -> str:
    """Friendly hints based on Telegram API error patterns."""
    low = body.lower()
    if "401" in body or "unauthorized" in low:
        return ("Token salah atau bot dihapus. Cek ulang token dari @BotFather.")
    if "400" in body and "chat not found" in low:
        return ("Chat ID tidak ditemukan. Pastikan Anda sudah klik /start "
                "ke bot Anda di Telegram dulu.")
    if "403" in body or "forbidden" in low:
        return ("Bot tidak punya izin kirim pesan. Buka chat ke bot Anda, "
                "klik /start, lalu coba lagi.")
    if "bad request" in low and "chat_id" in low:
        return "Chat ID format salah. Harus angka."
    return ""


def main() -> int:
    _print_header()

    token = _prompt_token()
    chat_id = _prompt_chat_id()

    print()
    print(f"  Token  : {token[:10]}... (length {len(token)})")
    print(f"  Chat ID: {chat_id}")
    print()
    print("Mengirim pesan tes ke Telegram...")

    ok, msg = _test_send(token, chat_id)

    if not ok:
        print(f"  ❌ GAGAL: {msg}")
        hint = _interpret_telegram_error(msg)
        if hint:
            print(f"  → Hint: {hint}")
        print()
        print(".env TIDAK diubah karena test gagal. Perbaiki dulu, lalu run ulang.")
        return 1

    print("  ✓ Pesan tes terkirim. Cek Telegram Anda sekarang.")
    print()

    confirm = input("Lanjut tulis ke .env? (Y/n): ").strip().lower()
    if confirm and confirm != "y":
        print("Batal. .env tidak diubah.")
        return 0

    lines = _read_env()
    new_lines = _update_env(lines, {
        "TELEGRAM_BOT_TOKEN": token,
        "TELEGRAM_CHAT_ID": chat_id,
    })
    _write_env(new_lines)

    print()
    print("=" * 60)
    print(" ✓ .env berhasil di-update")
    print("=" * 60)
    print()
    print("Restart paper bot untuk muat config baru:")
    print()
    print("  .venv\\Scripts\\python.exe -m src.accumulator_swing_cli "
          "paper run --eth 0.5 --usdc 2000")
    print()
    print("Saat boot, log akan menampilkan:")
    print("  Telegram notifications enabled.")
    print()
    print("Dan Anda akan dapat pesan [INFO] Swing accumulator started... di Telegram.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nDibatalkan.")
        sys.exit(0)
