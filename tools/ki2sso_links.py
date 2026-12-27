"""Account bindings for an SSO rehearsal, independent of service roles."""

import sqlite3
from contextlib import contextmanager


class AccountLinks:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS account_links (
                    service TEXT NOT NULL,
                    issuer TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    local_name TEXT NOT NULL,
                    PRIMARY KEY (service, issuer, subject),
                    UNIQUE (service, local_name)
                );
                CREATE TABLE IF NOT EXISTS sso_mode (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    generation INTEGER NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO sso_mode (id, enabled) VALUES (1, 0);
                CREATE TABLE IF NOT EXISTS sso_sessions (
                    service TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    PRIMARY KEY (service, token_hash)
                );
            """)
            if 'generation' not in {row[1] for row in db.execute('PRAGMA table_info(sso_mode)')}:
                db.execute('ALTER TABLE sso_mode ADD COLUMN generation INTEGER NOT NULL DEFAULT 0')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def bind(self, service, identity, local_name, verify_ownership):
        """Bind a provider-verified (issuer, subject) after fresh local reauthentication."""
        issuer, subject = identity
        if not issuer or not subject or not local_name:
            raise ValueError('Missing verified identity or local account')
        if not verify_ownership(local_name):
            raise PermissionError('Local ownership was not verified')
        with self.connect() as db:
            db.execute(
                'INSERT INTO account_links VALUES (?, ?, ?, ?)',
                (service, issuer, subject, local_name),
            )

    def set_enabled(self, enabled):
        with self.connect() as db:
            db.execute('UPDATE sso_mode SET enabled=?, generation=generation+1 WHERE id=1 AND enabled<>?',
                       (bool(enabled), bool(enabled)))

    def generation(self):
        with self.connect() as db:
            row = db.execute('SELECT generation FROM sso_mode WHERE enabled=1').fetchone()
            return row[0] if row else None

    def track(self, service, token_hash, generation):
        with self.connect() as db:
            return db.execute("""
                INSERT INTO sso_sessions
                SELECT ?, ?, generation FROM sso_mode WHERE enabled=1 AND generation=?
            """, (service, token_hash, generation)).rowcount == 1

    def session_allowed(self, service, token_hash):
        with self.connect() as db:
            row = db.execute("""
                SELECT enabled AND sso_mode.generation=sso_sessions.generation
                FROM sso_sessions, sso_mode WHERE service=? AND token_hash=?
            """, (service, token_hash)).fetchone()
            return row is None or bool(row[0])

    def resolve(self, service, identity, get_local_account):
        """Resolve the link and read the current authorization from the local service."""
        with self.connect() as db:
            row = db.execute("""
                SELECT local_name FROM account_links, sso_mode
                WHERE enabled=1 AND service=? AND issuer=? AND subject=?
            """, (service, *identity)).fetchone()
        if row:
            account = get_local_account(row[0])
            if account and account['enabled'] and not account['must_change']:
                return account
        return None
