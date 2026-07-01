"""
Authentication helper for anti-comms.

Google blocks sign-in from embedded Chromium browsers (QtWebEngine).
This module works around the restriction by importing the user's
existing Google session cookies from their system browser into the
QtWebEngine profile.

Supported browsers
------------------
* **Firefox** — cookies are stored unencrypted on Linux.
* **Chrome / Chromium** — cookies are AES-128-CBC encrypted with a key
  derived from the well-known passphrase ``peanuts`` (v10 scheme).
  The v11 scheme (GNOME Keyring) is *not* supported; users on v11 should
  use Firefox as the cookie source.
"""

from __future__ import annotations

import configparser
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

from PyQt6.QtCore import QDateTime, Qt, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkCookie
from PyQt6.QtWebEngineCore import QWebEngineCookieStore
from PyQt6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

# ── Cookie domain filter ────────────────────────────────────────────────

_GOOGLE_DOMAINS = (
    ".google.com",
    ".youtube.com",
    ".googleapis.com",
    ".gstatic.com",
    ".googleusercontent.com",
)


def _is_google_domain(host: str) -> bool:
    """Return True if *host* belongs to a Google-owned domain."""
    h = host.lower().lstrip(".")
    return any(h == d.lstrip(".") or h.endswith(d) for d in _GOOGLE_DOMAINS)


# ── Firefox ─────────────────────────────────────────────────────────────

# Candidate directories where Firefox stores its profiles.  The XDG path
# (~/.config/mozilla/firefox) is used on some distros (notably Arch).
if sys.platform == "win32":
    _appdata = os.environ.get("APPDATA")
    _FIREFOX_DIRS = (
        Path(_appdata) / "Mozilla" / "Firefox",
    ) if _appdata else ()
else:
    _FIREFOX_DIRS = (
        Path.home() / ".mozilla" / "firefox",
        Path.home() / ".config" / "mozilla" / "firefox",
        Path.home() / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
        Path.home() / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
    )


def _find_firefox_db() -> str | None:
    """Locate Firefox's ``cookies.sqlite`` for the default profile.

    Searches several well-known base directories and then inspects
    ``profiles.ini`` to identify the active profile.
    """
    for ff_dir in _FIREFOX_DIRS:
        if not ff_dir.is_dir():
            continue

        result = _search_firefox_dir(ff_dir)
        if result:
            print(f"[auth] Firefox cookies DB: {result}")
            return result

    print("[auth] No Firefox profile directory found")
    return None


def _search_firefox_dir(ff_dir: Path) -> str | None:
    """Search a single Firefox base directory for cookies.sqlite."""
    ini = ff_dir / "profiles.ini"
    if ini.exists():
        cfg = configparser.ConfigParser()
        cfg.read(ini)

        # Install* sections carry the *real* default for recent Firefox.
        for sec in cfg.sections():
            if sec.startswith("Install"):
                rel = cfg.get(sec, "Default", fallback=None)
                if rel:
                    db = ff_dir / rel / "cookies.sqlite"
                    if db.exists():
                        return str(db)

        # Fall back to Profile* sections with Default=1.
        for sec in cfg.sections():
            if not sec.startswith("Profile"):
                continue
            if cfg.get(sec, "Default", fallback="0") != "1":
                continue
            path = cfg.get(sec, "Path", fallback=None)
            if not path:
                continue
            is_rel = cfg.get(sec, "IsRelative", fallback="1") == "1"
            profile = (ff_dir / path) if is_rel else Path(path)
            db = profile / "cookies.sqlite"
            if db.exists():
                return str(db)

    # Last resort: first directory that contains cookies.sqlite.
    for db in sorted(ff_dir.glob("*/cookies.sqlite")):
        return str(db)
    return None


def read_firefox_cookies() -> list[dict] | None:
    """Extract Google-domain cookies from Firefox (unencrypted on Linux).

    The database is copied to a temporary directory first so that a
    running Firefox instance does not block reads.
    """
    db_path = _find_firefox_db()
    if not db_path:
        return None

    tmp = tempfile.mkdtemp(prefix="anticomms_ff_")
    tmp_db = os.path.join(tmp, "cookies.sqlite")
    try:
        shutil.copy2(db_path, tmp_db)
        for ext in ("-wal", "-shm"):
            src = db_path + ext
            if os.path.exists(src):
                shutil.copy2(src, tmp_db + ext)
                print(f"[auth] Copied Firefox {ext} file")

        conn = sqlite3.connect(tmp_db)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT name, value, host, path, expiry, "
            "isSecure, isHttpOnly FROM moz_cookies"
        ).fetchall()
        conn.close()

        print(f"[auth] Firefox DB total cookies: {len(rows)}")

        cookies: list[dict] = []
        for r in rows:
            if _is_google_domain(r["host"]):
                cookies.append(
                    {
                        "name": r["name"],
                        "value": r["value"],
                        "domain": r["host"],
                        "path": r["path"],
                        "expires": r["expiry"],
                        "secure": bool(r["isSecure"]),
                        "httponly": bool(r["isHttpOnly"]),
                    }
                )

        print(f"[auth] Google cookies matched: {len(cookies)}")
        if not cookies:
            # Log which Google-adjacent domains exist for diagnostics.
            domains = sorted({r["host"] for r in rows if "google" in r["host"].lower()})
            print(f"[auth] Google-like domains in DB: {domains[:15]}")

        return cookies or None

    except Exception as exc:  # noqa: BLE001
        print(f"[auth] Firefox cookie read failed: {exc}")
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Windows Decryption Helpers ──────────────────────────────────────────

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    def _decrypt_dpapi(encrypted_bytes: bytes) -> bytes:
        crypt32 = ctypes.windll.crypt32
        
        in_blob = DATA_BLOB()
        in_blob.cbData = len(encrypted_bytes)
        in_blob.pbData = ctypes.cast(
            ctypes.create_string_buffer(encrypted_bytes),
            ctypes.POINTER(ctypes.c_char)
        )
        
        out_blob = DATA_BLOB()
        
        success = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            0,
            ctypes.byref(out_blob)
        )
        
        if not success:
            raise OSError("CryptUnprotectData failed.")
            
        decrypted_data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        return decrypted_data

    def _get_windows_master_key(local_state_path: str) -> bytes | None:
        try:
            with open(local_state_path, "r", encoding="utf-8") as f:
                local_state = json.load(f)
            encrypted_key_b64 = local_state["os_crypt"]["encrypted_key"]
            import base64
            encrypted_key = base64.b64decode(encrypted_key_b64)
            if encrypted_key[:5] == b"DPAPI":
                encrypted_key = encrypted_key[5:]
            else:
                return None
            return _decrypt_dpapi(encrypted_key)
        except Exception as e:
            print(f"[auth] Failed to retrieve master key from {local_state_path}: {e}")
            return None

    def _decrypt_windows_cookie(blob: bytes, master_key: bytes) -> str | None:
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:
            print("[auth] cryptography package is not installed. Please run 'pip install cryptography'.")
            return None
        try:
            if len(blob) < 15:
                return None
            nonce = blob[3:15]
            ciphertext = blob[15:]
            aesgcm = AESGCM(master_key)
            decrypted = aesgcm.decrypt(nonce, ciphertext, None)
            return decrypted.decode("utf-8")
        except Exception as e:
            print(f"[auth] Failed to decrypt Windows cookie: {e}")
            return None


# ── Chrome / Chromium / Edge ────────────────────────────────────────────

def _find_chrome_dbs() -> list[tuple[str, str, str | None]]:
    """Return list of (cookies_db_path, browser_label, local_state_path)."""
    dbs = []
    if sys.platform == "win32":
        localappdata_str = os.environ.get("LOCALAPPDATA")
        if not localappdata_str:
            return dbs
        localappdata = Path(localappdata_str)
        
        candidates = [
            (localappdata / "Google" / "Chrome" / "User Data", "Chrome"),
            (localappdata / "Microsoft" / "Edge" / "User Data", "Edge"),
            (localappdata / "Google" / "Chrome Beta" / "User Data", "Chrome Beta"),
            (localappdata / "Google" / "Chrome SxS" / "User Data", "Chrome Canary"),
            (localappdata / "Chromium" / "User Data", "Chromium"),
        ]
        
        for user_data, label in candidates:
            if not user_data.is_dir():
                continue
            
            profiles = ["Default"]
            for p_dir in user_data.glob("Profile *"):
                if p_dir.is_dir():
                    profiles.append(p_dir.name)
            
            local_state = user_data / "Local State"
            local_state_path = str(local_state) if local_state.exists() else None
            
            for profile in profiles:
                profile_dir = user_data / profile
                if not profile_dir.is_dir():
                    continue
                
                for sub in ("Network/Cookies", "Cookies"):
                    cookie_db = profile_dir / sub
                    if cookie_db.exists():
                        dbs.append((str(cookie_db), f"{label} ({profile})", local_state_path))
                        break
    else:
        home = Path.home()
        candidates = [
            (home / ".config/google-chrome", "Chrome"),
            (home / ".config/chromium", "Chromium"),
            (home / ".config/google-chrome-beta", "Chrome Beta"),
            (home / ".config/google-chrome-unstable", "Chrome Dev"),
        ]
        for base, label in candidates:
            if not base.is_dir():
                continue
            
            profiles = ["Default"]
            for p_dir in base.glob("Profile *"):
                if p_dir.is_dir():
                    profiles.append(p_dir.name)
            for profile in profiles:
                profile_dir = base / profile
                if not profile_dir.is_dir():
                    continue
                
                for sub in ("Network/Cookies", "Cookies"):
                    cookie_db = profile_dir / sub
                    if cookie_db.exists():
                        dbs.append((str(cookie_db), f"{label} ({profile})", None))
                        break
    return dbs


def _decrypt_v10(blob: bytes) -> str | None:
    """Decrypt a Chrome **v10** encrypted cookie value on Linux.

    v10 uses AES-128-CBC with a key derived via PBKDF2-SHA1 from the
    passphrase ``peanuts`` (salt ``saltysalt``, 1 iteration).
    """
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers import (
            Cipher,
            algorithms,
            modes,
        )
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError:
        return None

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA1(),
        length=16,
        salt=b"saltysalt",
        iterations=1,
    )
    key = kdf.derive(b"peanuts")
    cipher = Cipher(algorithms.AES(key), modes.CBC(b" " * 16))
    dec = cipher.decryptor()
    try:
        raw = dec.update(blob[3:]) + dec.finalize()
    except Exception:
        return None
    # Strip PKCS#7 padding.
    pad = raw[-1]
    if isinstance(pad, int) and 1 <= pad <= 16 and raw[-pad:] == bytes([pad]) * pad:
        raw = raw[:-pad]
    return raw.decode("utf-8", errors="replace")


def _read_cookies_from_chrome_db(db_path: str, label: str, local_state_path: str | None) -> list[dict] | None:
    tmp = tempfile.mkdtemp(prefix="anticomms_cr_")
    tmp_db = os.path.join(tmp, "Cookies")
    try:
        shutil.copy2(db_path, tmp_db)
        for ext in ("-wal", "-shm", "-journal"):
            src = db_path + ext
            if os.path.exists(src):
                shutil.copy2(src, tmp_db + ext)

        conn = sqlite3.connect(tmp_db)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT name, value, encrypted_value, host_key, path, "
            "expires_utc, is_secure, is_httponly FROM cookies"
        ).fetchall()
        conn.close()

        master_key = None
        if sys.platform == "win32" and local_state_path:
            master_key = _get_windows_master_key(local_state_path)

        # Chrome epoch: microseconds since 1601-01-01 00:00:00 UTC.
        _CHROME_EPOCH_DELTA = 11_644_473_600

        cookies: list[dict] = []
        for r in rows:
            if not _is_google_domain(r["host_key"]):
                continue

            value = r["value"]
            if not value and r["encrypted_value"]:
                enc = bytes(r["encrypted_value"])
                if sys.platform == "win32":
                    if master_key:
                        value = _decrypt_windows_cookie(enc, master_key)
                else:
                    if enc[:3] == b"v10":
                        value = _decrypt_v10(enc)

            if not value:
                continue

            exp = r["expires_utc"]
            unix_exp = max(0, int(exp / 1_000_000 - _CHROME_EPOCH_DELTA)) if exp else 0

            cookies.append(
                {
                    "name": r["name"],
                    "value": value,
                    "domain": r["host_key"],
                    "path": r["path"],
                    "expires": unix_exp,
                    "secure": bool(r["is_secure"]),
                    "httponly": bool(r["is_httponly"]),
                }
            )
        return cookies or None

    except Exception as exc:
        print(f"[auth] {label} cookie read failed: {exc}")
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def read_chrome_cookies() -> list[dict] | None:
    """Extract Google-domain cookies from Chrome/Chromium/Edge (cross-platform)."""
    dbs = _find_chrome_dbs()
    if not dbs:
        return None

    for db_path, label, local_state_path in dbs:
        cookies = _read_cookies_from_chrome_db(db_path, label, local_state_path)
        if cookies:
            return cookies
    return None


# ── Cookie injection ────────────────────────────────────────────────────

def import_cookies(cookie_store: QWebEngineCookieStore) -> tuple[bool, str]:
    """Import Google cookies from the system browser into *cookie_store*.

    Tries Firefox first (no decryption needed), then Chrome/Chromium.
    Returns ``(success, human_readable_message)``.
    """
    cookie_store.deleteAllCookies()
    for reader, label in (
        (read_firefox_cookies, "Firefox"),
        (read_chrome_cookies, "Chrome/Chromium/Edge"),
    ):
        cookies = reader()
        if cookies:
            n = _inject(cookie_store, cookies)
            return True, f"Imported {n} Google cookies from {label}."

    return False, (
        "No Google cookies found.\n"
        "Please sign in to Google in your system browser "
        "(Firefox, Chrome, or Edge), then try again."
    )


def _inject(store: QWebEngineCookieStore, cookies: list[dict]) -> int:
    """Push a list of cookie dicts into the QtWebEngine cookie store.

    Each cookie is injected with an *origin* URL matching its own domain
    so that Chromium's domain-validation logic accepts it.  Using a
    single origin (e.g. ``www.google.com``) silently rejects cookies
    whose domain doesn't match (``accounts.google.com``, ``.youtube.com``,
    etc.).
    """
    n = 0
    for c in cookies:
        qc = QNetworkCookie()
        qc.setName(c["name"].encode())
        qc.setValue(c["value"].encode())
        qc.setDomain(c["domain"])
        qc.setPath(c["path"])
        qc.setSecure(c["secure"])
        qc.setHttpOnly(c["httponly"])
        if c["expires"] > 0:
            qc.setExpirationDate(QDateTime.fromSecsSinceEpoch(c["expires"]))

        # Build an origin that the cookie store will accept for this
        # cookie's domain.  E.g. domain ".google.com" → origin
        # "https://google.com/", domain "accounts.google.com" →
        # "https://accounts.google.com/".
        domain = c["domain"].lstrip(".")
        scheme = "https" if c["secure"] else "http"
        origin = QUrl(f"{scheme}://{domain}/")

        store.setCookie(qc, origin)
        n += 1
    return n


# ── Login overlay widget ────────────────────────────────────────────────

class LoginOverlay(QWidget):
    """Translucent overlay displayed while the user authenticates in
    their system browser.

    Emits :pyqt:`retry_clicked` when the user confirms sign-in is done.
    """

    retry_clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None, service_name: str = "Google Comms") -> None:
        super().__init__(parent)
        self.service_name = service_name
        self.setAutoFillBackground(True)

        # Semi-transparent dark backdrop.
        pal = self.palette()
        bg = pal.color(pal.ColorRole.Window)
        bg.setAlpha(235)
        pal.setColor(pal.ColorRole.Window, bg)
        self.setPalette(pal)

        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setFixedWidth(480)
        card.setStyleSheet(
            "QFrame { background: #1e1e24; border-radius: 14px; padding: 36px; border: 1px solid rgba(255, 255, 255, 0.08); }"
        )
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(18)

        # ─ Title ─
        title = QLabel("🔐  Sign in required")
        title.setStyleSheet("font-size: 21px; font-weight: 700; color: #ffffff;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(title)

        # ─ Instructions ─
        body = QLabel(
            "Google requires authentication through a full browser.\n\n"
            "1.  A browser window has been opened for you\n"
            "2.  Sign in to your Google account there\n"
            "3.  Return here and click the button below"
        )
        body.setStyleSheet("font-size: 14px; color: #a0aec0;")
        body.setWordWrap(True)
        card_layout.addWidget(body)

        # ─ Retry button ─
        self.btn = QPushButton(f"✓  I've signed in — load {service_name}")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setStyleSheet(
            "QPushButton {"
            "  background: #3b82f6; color: #ffffff; border: none;"
            "  border-radius: 8px; padding: 14px 20px;"
            "  font-size: 15px; font-weight: 600;"
            "}"
            "QPushButton:hover  { background: #2563eb; }"
            "QPushButton:pressed { background: #1d4ed8; }"
        )
        self.btn.clicked.connect(self.retry_clicked.emit)
        card_layout.addWidget(self.btn)

        # ─ Status label (hidden by default) ─
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.hide()
        card_layout.addWidget(self._status)

        root.addWidget(card)

    def set_service_name(self, service_name: str) -> None:
        """Dynamically update the button label text."""
        self.service_name = service_name
        self.btn.setText(f"✓  I've signed in — load {service_name}")

    def show_message(self, text: str, *, error: bool = False) -> None:
        """Display a status message on the overlay card."""
        colour = "#ff8a80" if error else "#a5d6a7"
        self._status.setStyleSheet(f"font-size: 13px; color: {colour};")
        self._status.setText(text)
        self._status.show()

    def clear_message(self) -> None:
        """Hide the status label."""
        self._status.hide()

    def resizeEvent(self, event):  # noqa: N802
        """Keep the overlay covering its parent widget."""
        super().resizeEvent(event)
        if self.parent():
            self.setGeometry(self.parent().rect())
