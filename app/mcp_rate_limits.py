"""Bounded, durable request throttling for the optional MCP HTTP endpoint."""
import hashlib
import time

from app import database

MAX_BUCKETS = 10_000
_HASH_DOMAIN = b"household-six-mcp-http-rate-limit-v1\0"


def _bucket_hash(key):
    return hashlib.sha256(_HASH_DOMAIN + key.encode("utf-8")).hexdigest()


def _now():
    return time.time()


def allow(path, key, *, limit=120, window_seconds=60):
    """Consume one bounded per-key request slot; unseen keys fail closed at capacity."""
    if not isinstance(key, str) or not key or not isinstance(limit, int) or limit < 1:
        raise ValueError("A key and positive request limit are required.")
    if not isinstance(window_seconds, int) or window_seconds < 1:
        raise ValueError("A positive rate-limit window is required.")
    now = _now()
    bucket = _bucket_hash(key)
    with database.LegacyConnection(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM mcp_http_rate_limits WHERE window_started<=?",
            (now - window_seconds,),
        )
        current = connection.execute(
            "SELECT window_started,request_count FROM mcp_http_rate_limits WHERE bucket_hash=?",
            (bucket,),
        ).fetchone()
        if current is None:
            count = connection.execute("SELECT COUNT(*) FROM mcp_http_rate_limits").fetchone()[0]
            if count >= MAX_BUCKETS:
                connection.commit()
                return False
            connection.execute(
                "INSERT INTO mcp_http_rate_limits(bucket_hash,window_started,request_count) VALUES(?,?,1)",
                (bucket, now),
            )
            connection.commit()
            return True
        if current[1] >= limit:
            connection.commit()
            return False
        connection.execute(
            "UPDATE mcp_http_rate_limits SET request_count=request_count+1 WHERE bucket_hash=?",
            (bucket,),
        )
        connection.commit()
        return True
