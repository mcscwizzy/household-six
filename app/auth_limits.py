"""Bounded, durable request throttling for local authentication flows."""
import hashlib
import time

from app import database


WINDOW_SECONDS = 10 * 60
MAX_BUCKETS = 10_000
_HASH_DOMAIN = b"household-six-auth-rate-limit-v1\0"


def _bucket_hash(key):
    if not isinstance(key, str):
        raise TypeError("rate-limit keys must be strings")
    return hashlib.sha256(_HASH_DOMAIN + key.encode("utf-8")).hexdigest()


def _prune_expired(con, now):
    con.execute(
        "DELETE FROM auth_rate_limits WHERE window_started<=? AND blocked_until<=?",
        (now - WINDOW_SECONDS, now),
    )


def rate_limited(path, key):
    """Return whether a key is blocked, failing closed for unseen keys at capacity."""
    now = time.time()
    bucket = _bucket_hash(key)
    with database.LegacyConnection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        _prune_expired(con, now)
        row = con.execute(
            "SELECT window_started,blocked_until FROM auth_rate_limits WHERE bucket_hash=?",
            (bucket,),
        ).fetchone()
        if row:
            return now - row["window_started"] < WINDOW_SECONDS and row["blocked_until"] > now
        count = con.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0]
        return count >= MAX_BUCKETS


def record_failures(path, attempts):
    """Increment failure counters atomically; each attempt is (key, threshold)."""
    now = time.time()
    attempts = list(attempts)
    hashed_attempts = [(_bucket_hash(key), threshold) for key, threshold in attempts]
    if any(not isinstance(threshold, int) or threshold < 1 for _, threshold in attempts):
        raise ValueError("rate-limit thresholds must be positive integers")
    with database.LegacyConnection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        _prune_expired(con, now)
        for bucket, threshold in hashed_attempts:
            row = con.execute(
                "SELECT failure_count,window_started,blocked_until FROM auth_rate_limits WHERE bucket_hash=?",
                (bucket,),
            ).fetchone()
            if row:
                if now - row["window_started"] >= WINDOW_SECONDS:
                    count, started, blocked = 0, now, 0
                else:
                    count, started, blocked = row["failure_count"], row["window_started"], row["blocked_until"]
            else:
                count = con.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0]
                if count >= MAX_BUCKETS:
                    continue
                count, started, blocked = 0, now, 0
            count += 1
            if count >= threshold:
                blocked = max(blocked, started + WINDOW_SECONDS)
            con.execute(
                """INSERT INTO auth_rate_limits(bucket_hash,failure_count,window_started,blocked_until)
                   VALUES(?,?,?,?) ON CONFLICT(bucket_hash) DO UPDATE SET
                   failure_count=excluded.failure_count,window_started=excluded.window_started,
                   blocked_until=excluded.blocked_until""",
                (bucket, count, started, blocked),
            )


def clear(path, key):
    """Clear one successful identity bucket without touching its client address."""
    with database.LegacyConnection(path) as con:
        con.execute("DELETE FROM auth_rate_limits WHERE bucket_hash=?", (_bucket_hash(key),))
