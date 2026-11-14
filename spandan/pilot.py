"""Trust configuration for an isolated SPANDAN pilot workstation."""

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from hmac import compare_digest
from pathlib import Path


@dataclass(frozen=True)
class Pilot:
    accounts: dict
    public_key: bytes

    @classmethod
    def from_environment(cls):
        mode = os.environ.get('SPANDAN_MODE', 'demo')
        if mode == 'demo':
            return None
        if mode != 'pilot':
            raise ValueError('SPANDAN_MODE must be demo or pilot.')
        config = os.environ.get('SPANDAN_PILOT_ACCOUNTS')
        key = os.environ.get('SPANDAN_KB_REVIEW_KEY')
        if not config or not key:
            raise ValueError('Pilot mode requires an accounts file and a trusted KB review public key.')
        accounts = json.loads(Path(config).read_text(encoding='utf-8'))
        if not isinstance(accounts, dict) or not accounts or any(
            not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', user)
            or not isinstance(account, dict)
            or account.get('role') not in ('officer', 'approver')
            or not isinstance(account.get('sha256'), str)
            or not re.fullmatch(r'[a-f0-9]{64}', account['sha256'])
            for user, account in accounts.items()
        ):
            raise ValueError('Invalid pilot accounts file.')
        if not any(a['role'] == 'approver' for a in accounts.values()):
            raise ValueError('At least one pilot approver is required.')
        return cls(accounts, Path(key).read_bytes())

    def authenticate(self, authorization):
        try:
            scheme, encoded = authorization.split(' ', 1)
            if scheme.lower() != 'basic':
                return None
            user, secret = base64.b64decode(encoded, validate=True).decode().split(':', 1)
        except (ValueError, binascii.Error):
            return None
        account = self.accounts.get(user)
        if not account or not compare_digest(hashlib.sha256(secret.encode()).hexdigest(), account['sha256']):
            return None
        return {'id': user, 'role': account['role']}

    def verify_release(self, root, manifest):
        """Verify detached SHA-256 signature against the configured review key."""
        if len(manifest) > 4 * 1024 * 1024:
            raise ValueError('KB manifest exceeds the pilot size limit.')
        signature = (root / 'RELEASE.sig').read_bytes()
        if not 0 < len(signature) <= 16384:
            raise ValueError('Invalid KB review signature.')
        with tempfile.TemporaryDirectory(prefix='spandan-kb-review-') as folder:
            public_key = Path(folder) / 'public.pem'
            signature_file = Path(folder) / 'manifest.sig'
            public_key.write_bytes(self.public_key)
            signature_file.write_bytes(signature)
            result = subprocess.run(
                ['openssl', 'dgst', '-sha256', '-verify', str(public_key), '-signature', str(signature_file)],
                input=manifest, capture_output=True, timeout=5,
            )
        if result.returncode != 0:
            raise ValueError('The KB review signature is invalid.')
        data = json.loads(manifest)
        if data.get('status') != 'approved' or not isinstance(data.get('reviewed_by'), str) or not data['reviewed_by'].strip():
            raise ValueError('A signed pilot release requires approved status and a reviewer identity.')
        return data
