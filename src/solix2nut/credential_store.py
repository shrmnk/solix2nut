"""Encrypted credential store (Fernet) + .env file maintenance.

Credentials are NEVER stored plaintext after migration. The encrypted
store file holds one Fernet-encrypted JSON blob with every credential
field (Anker email/password/country/serial, InfluxDB URL/token/org/
bucket). The decryption key lives in the .env file as DECRYPTION_KEY
(a Fernet-format key string). The .env file is chmod 600 in deployment;
that permission is the protection for the key, and the docs say so
plainly: key and ciphertext live on the same box, so the encryption
protects against store-file / backup / repo leaks, NOT against .env
disclosure. Losing the key orphans the store: re-enter via the UI.

Legacy plaintext credential vars in .env still load (with a loud
once-per-startup warning), and the settings UI's next save migrates
them into the store and blanks the plaintext fields. Precedence:
encrypted store wins over plaintext .env fields; both present and
differing warns. A present-but-undecryptable store (missing key,
wrong key, tampered blob) fails closed: no credentials resolve,
never a crash, never a plaintext fallback.

Nothing in this module ever logs a credential value. All file writes
are atomic (temp file in the same directory + rename) and chmod 600.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile

from cryptography.fernet import Fernet, InvalidToken

LOGGER = logging.getLogger(__name__)

CREDENTIAL_KEYS = (
    "ANKER_EMAIL",
    "ANKER_PASSWORD",
    "ANKER_COUNTRY",
    "ANKER_DEVICE_SN",
    "INFLUXDB_URL",
    "INFLUXDB_TOKEN",
    "INFLUXDB_ORG",
    "INFLUXDB_BUCKET",
)

# Fields the settings form manages. ANKER_DEVICE_MODEL is a plain
# (non-secret) model tag and stays in .env; it is not a credential.
DEFAULT_STORE_REL_PATH = "data/credentials.enc"
DEFAULT_ENV_FILE = ".env"

_ASSIGN_RE = re.compile(
    r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


class CredentialStoreError(Exception):
    """Raised only for save/write failures; never carries a value."""


def generate_decryption_key():
    """A fresh Fernet-format key string (base64-encoded 32 bytes)."""
    return Fernet.generate_key().decode("ascii")


def _fernet(key):
    try:
        return Fernet(str(key).strip().encode("ascii"))
    except Exception as exc:
        raise CredentialStoreError("invalid decryption key") from exc


def encrypt_credentials(key, values):
    """Encrypt a dict of credential fields. Returns bytes (Fernet token)."""
    payload = {k: str(values.get(k, "") or "") for k in CREDENTIAL_KEYS}
    blob = json.dumps(payload, sort_keys=True).encode("utf-8")
    return _fernet(key).encrypt(blob)


def decrypt_credentials(key, blob):
    """Decrypt a store blob. Raises CredentialStoreError on any failure."""
    try:
        raw = _fernet(key).decrypt(blob)
    except InvalidToken as exc:
        raise CredentialStoreError("credential store cannot be decrypted") from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise CredentialStoreError("credential store is not valid") from exc
    if not isinstance(parsed, dict):
        raise CredentialStoreError("credential store is not valid")
    return {k: str(parsed.get(k, "") or "") for k in CREDENTIAL_KEYS}


def _atomic_write(path, data, mode=0o600):
    """Write bytes atomically (temp file + rename) with the given mode.

    Bind-mounted files (e.g. the .env file bind-mounted into the
    container at /app/.env, where /app itself is not writable by the
    app user) cannot take a temp file + rename in their directory. In
    that case fall back to writing through the destination path
    itself, which updates the bind-mounted host file in place. The
    fallback is not atomic, but it is the only write that can reach a
    bind-mounted file; atomicity is preserved wherever the directory
    is writable.
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    try:
        fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".tmp-")
    except OSError:
        _direct_write(path, data, mode)
        return
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except OSError:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        _direct_write(path, data, mode)
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _direct_write(path, data, mode=0o600):
    """Write bytes through the destination path (bind-mount safe)."""
    with open(path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _env_quote(value):
    text = str(value)
    if text == "":
        return ""
    if re.search(r"[\s#\"'\\$`!]", text):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return '"{}"'.format(escaped)
    return text


def parse_env_file(path):
    """Parse a .env file without touching os.environ. Missing -> {}."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return {}
    from .config import parse_dotenv_text

    return parse_dotenv_text(text)


def update_env_file(path, updates, clear_keys=()):
    """Atomically update KEY=VALUE lines, preserving comments/order.

    Existing keys are replaced in place (first and any duplicate
    occurrences); missing keys are appended. ``clear_keys`` are written
    as empty (``KEY=``). Other lines — comments, blanks, unrelated vars —
    are preserved byte-for-byte. The result is chmod 600.
    """
    updates = dict(updates)
    clear = set(clear_keys)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        existed = True
    except OSError:
        lines = []
        existed = False
    seen = set()
    out = []
    for line in lines:
        match = _ASSIGN_RE.match(line)
        if not match:
            out.append(line)
            continue
        prefix, key, _old = match.groups()
        if key in clear:
            out.append("{}=".format(prefix + key))
            seen.add(key)
        elif key in updates:
            out.append("{}{}={}".format(prefix, key, _env_quote(updates[key])))
            seen.add(key)
        else:
            out.append(line)
    for key in list(updates) + [k for k in clear if k not in updates]:
        if key not in seen:
            if key in clear and key not in updates:
                out.append("{}=".format(key))
            else:
                out.append("{}={}".format(key, _env_quote(updates[key])))
            seen.add(key)
    text = "\n".join(out) + ("\n" if out else "")
    try:
        _atomic_write(path, text.encode("utf-8"))
    except OSError as exc:
        raise CredentialStoreError("could not write env file") from exc
    return existed


def read_settings_ui_flag(env_file_path, fallback=False):
    """SETTINGS_UI is enabled ONLY when exactly the string 'true'.

    Re-read from the .env file on every call so the off-switch takes
    effect on the next request without a restart. Falls back to the
    process-environment value when the file cannot be read.
    """
    if env_file_path:
        values = parse_env_file(env_file_path)
        if "SETTINGS_UI" in values:
            return values["SETTINGS_UI"] == "true"
    return bool(fallback)


def load_store_values(store_path, decryption_key):
    """Return (values dict, status).

    Status is one of: 'absent' (no store file), 'ok', 'no_key'
    (store exists but no key was supplied), 'corrupt' (present but
    undecryptable or invalid). A present-but-unreadable store fails
    closed: values is {} and the caller must not fall back to
    plaintext for those fields.
    """
    try:
        with open(store_path, "rb") as fh:
            blob = fh.read()
    except OSError:
        return {}, "absent"
    if not decryption_key:
        return {}, "no_key"
    try:
        return decrypt_credentials(decryption_key, blob), "ok"
    except CredentialStoreError:
        return {}, "corrupt"


def resolve_credentials(plaintext, store_values, store_status):
    """Merge plaintext .env fields with the encrypted store.

    Returns (resolved dict, flags dict). The store wins when it
    resolves; a present-but-unreadable store fails closed to {}.
    ``plaintext_warning`` is set when any plaintext credential field
    is non-empty (legacy path). ``store_wins_warning`` is set when
    both sources are present and differ on at least one field.
    """
    resolved = {k: str(plaintext.get(k, "") or "") for k in CREDENTIAL_KEYS}
    plaintext_present = any(resolved.values())
    flags = {
        "plaintext_warning": bool(plaintext_present),
        "store_wins_warning": False,
        "store_unreadable": store_status in ("no_key", "corrupt"),
        "store_present": store_status != "absent",
    }
    if store_status == "ok":
        differing = any(
            store_values.get(k, "") != resolved[k] for k in CREDENTIAL_KEYS
        )
        if plaintext_present and differing:
            flags["store_wins_warning"] = True
        resolved = {k: str(store_values.get(k, "") or "") for k in CREDENTIAL_KEYS}
    elif store_status in ("no_key", "corrupt"):
        resolved = {k: "" for k in CREDENTIAL_KEYS}
    return resolved, flags


def save_credentials(env_file_path, store_path, submitted, existing_key=None):
    """Persist a settings-UI save: encrypted store + migrated .env.

    ``submitted`` maps credential keys to new values; blank values
    preserve the currently resolved value. If no DECRYPTION_KEY is in
    the .env file, one is generated and written there atomically in
    the same save. Plaintext credential fields in .env are blanked
    (migration). Returns (presence dict, key_created bool).
    """
    if not env_file_path:
        raise CredentialStoreError("no env file path configured")
    current_env = parse_env_file(env_file_path)
    key = (existing_key or "").strip() or (current_env.get("DECRYPTION_KEY", "") or "").strip()
    key_created = False
    if not key:
        key = generate_decryption_key()
        key_created = True
    store_values, store_status = load_store_values(store_path, key)
    plaintext = {k: current_env.get(k, "") for k in CREDENTIAL_KEYS}
    resolved, _flags = resolve_credentials(plaintext, store_values, store_status)
    merged = dict(resolved)
    for field in CREDENTIAL_KEYS:
        value = submitted.get(field)
        if value is None:
            continue
        text = str(value).strip()
        if text != "":
            merged[field] = text
    blob = encrypt_credentials(key, merged)
    try:
        _atomic_write(store_path, blob)
    except OSError as exc:
        raise CredentialStoreError("could not write credential store") from exc
    updates = {"DECRYPTION_KEY": key}
    update_env_file(env_file_path, updates, clear_keys=CREDENTIAL_KEYS)
    presence = {k: bool(merged[k]) for k in CREDENTIAL_KEYS}
    return presence, key_created


def set_settings_ui(env_file_path, enabled):
    """Write SETTINGS_UI=true/false into .env, preserving everything else."""
    if not env_file_path:
        raise CredentialStoreError("no env file path configured")
    update_env_file(env_file_path, {"SETTINGS_UI": "true" if enabled else "false"})


def presence_from_values(values):
    return {k: bool(str(values.get(k, "") or "")) for k in CREDENTIAL_KEYS}
