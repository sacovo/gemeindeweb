import hashlib

from django.conf import settings
from django.core.cache import cache

from apps.forms.spam import grouped


def _digest(value):
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()[:32]


def client_ip(request):
    if settings.ADMIN_TRUST_PROXY_IP:
        header = request.META.get(settings.ADMIN_PROXY_IP_HEADER, "")
        parts = [part.strip() for part in header.split(",") if part.strip()]
        if parts:
            return grouped(parts[-1]) or parts[-1]
    address = (request.META.get("REMOTE_ADDR") or "unknown").strip()
    return grouped(address) or address


def _pair_key(scope, ip, account):
    norm_ip = (ip or "").strip()
    norm_acct = (account or "").strip().lower()
    if norm_ip and norm_acct:
        return f"accounts:rl:{scope}:pair:{_digest(f'{norm_ip}|{norm_acct}')}"
    return None


def _key_limits(scope, ip, account):
    items = []
    norm_ip = (ip or "").strip()
    norm_acct = (account or "").strip().lower()
    pair = _pair_key(scope, norm_ip, norm_acct)
    if pair:
        items.append((pair, settings.ADMIN_RATE_LIMIT_PAIR_ATTEMPTS))
    if norm_ip:
        items.append((f"accounts:rl:{scope}:ip:{_digest(norm_ip)}", settings.ADMIN_RATE_LIMIT_IP_ATTEMPTS))
    if norm_acct:
        acct_limit = (
            settings.ADMIN_RATE_LIMIT_OTP_ACCOUNT_ATTEMPTS
            if scope in ("otp", "reauth")
            else settings.ADMIN_RATE_LIMIT_ACCOUNT_ATTEMPTS
        )
        items.append((f"accounts:rl:{scope}:acct:{_digest(norm_acct)}", acct_limit))
    return items


def is_rate_limited(scope, ip, account=""):
    return any((cache.get(key) or 0) >= limit for key, limit in _key_limits(scope, ip, account))


def record_failure(scope, ip, account=""):
    window = settings.ADMIN_RATE_LIMIT_WINDOW
    for key, _limit in _key_limits(scope, ip, account):
        if cache.add(key, 1, timeout=window):
            continue
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=window)


def clear_failures(scope, ip, account):
    """Clear only the account+address counter so shared or targeted limits stay intact."""
    pair = _pair_key(scope, ip, account)
    if pair:
        cache.delete(pair)
