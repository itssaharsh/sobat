"""Generate a DEV Ed25519 signing key pair for the ONDC adapter into .ondc-keys/ (git-ignored).

    python scripts/gen_ondc_key.py
    export ONDC_SIGNING_PRIVATE_KEY=$(cat .ondc-keys/signing_private_key.txt)

The public key is what you send as signing_public_key in the registry /subscribe call.
Production keys should be generated and held by whoever owns the subscriber_id.
"""
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import ondc  # noqa: E402

out = Path(__file__).resolve().parent.parent / ".ondc-keys"
out.mkdir(mode=0o700, exist_ok=True)
priv, pub = ondc.gen_keypair()
(out / "signing_private_key.txt").write_text(priv + "\n")
os.chmod(out / "signing_private_key.txt", stat.S_IRUSR | stat.S_IWUSR)
(out / "signing_public_key.txt").write_text(pub + "\n")
print(f"wrote {out}/signing_private_key.txt (secret) and signing_public_key.txt\npublic key: {pub}")
