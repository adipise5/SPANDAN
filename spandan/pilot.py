"""Trust configuration for an isolated SPANDAN pilot workstation."""

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from dataclasses import dataclass
from hmac import compare_digest
from pathlib import Path


ROLES = ('officer', 'legal', 'translator', 'admin')
IDENTIFIER = r'[A-Za-z0-9_.-]{1,100}'


def password_hash(secret, salt=None):
    salt = salt or secrets.token_hex(16)
    value = hashlib.scrypt(secret.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f'{salt}:{value.hex()}'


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
        if not config:
            raise ValueError('Pilot mode requires an accounts file.')
        accounts = json.loads(Path(config).read_text(encoding='utf-8'))
        if not isinstance(accounts, dict) or not accounts or any(
            not re.fullmatch(IDENTIFIER, user)
            or not isinstance(account, dict)
            or account.get('role') not in (*ROLES, 'approver')
            or ('station' in account and (account['role'] != 'officer'
                or not isinstance(account['station'], str) or not re.fullmatch(IDENTIFIER, account['station'])))
            or (account.get('role') == 'officer' and 'station' not in account
                and any(isinstance(a, dict) and a.get('role') in ('legal', 'admin', 'translator')
                        for a in accounts.values()))
            or not (
                isinstance(account.get('password_hash'), str)
                and re.fullmatch(r'[a-f0-9]{32}:[a-f0-9]{128}', account['password_hash'])
                or account.get('role') in ('officer', 'approver') and 'station' not in account
                and isinstance(account.get('sha256'), str)
                and re.fullmatch(r'[a-f0-9]{64}', account['sha256'])
            )
            for user, account in accounts.items()
        ):
            raise ValueError('Invalid pilot accounts file.')
        if not any(a['role'] in ('approver', 'legal', 'admin') for a in accounts.values()):
            raise ValueError('Configure a pilot administrator or legal reviewer.')
        return cls(accounts, Path(key).read_bytes() if key else b'')

    def authenticate(self, authorization, conn=None):
        try:
            scheme, encoded = authorization.split(' ', 1)
            if scheme.lower() != 'basic':
                return None
            user, secret = base64.b64decode(encoded, validate=True).decode().split(':', 1)
        except (ValueError, binascii.Error):
            return None
        return self.sign_in(user, secret, conn)

    def account(self, user, conn=None):
        if user in self.accounts:
            return self.accounts[user]
        if conn is not None:
            row = conn.execute('SELECT * FROM managed_accounts WHERE id=? AND enabled=1', (user,)).fetchone()
            if row:
                return dict(row)
        return None

    def principal(self, user, conn):
        account = self.account(user, conn)
        if account:
            return {'id': user, 'role': account['role'], 'station': account.get('station')}
        return None

    def sign_in(self, user, secret, conn=None):
        if len(secret) > 256:
            return None
        account = self.account(user, conn)
        if not account:
            return None
        stored = account.get('password_hash')
        expected = password_hash(secret, stored.split(':')[0]) if stored else hashlib.sha256(secret.encode()).hexdigest()
        if not compare_digest(expected, stored or account['sha256']):
            return None
        return self.principal(user, conn)

    def verify_release(self, root, manifest):
        """Verify detached SHA-256 signature against the configured review key."""
        if not self.public_key:
            raise ValueError('Configure a trusted KB review public key before loading an operative release.')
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
