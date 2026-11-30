import secrets
import time


_TTL_SECONDS = 300
_MAX_PENDING = 1000
_challenges: dict[str, tuple[str, float]] = {}


def _purge(now: float) -> None:
    expired = [key for key, (_, deadline) in _challenges.items() if deadline <= now]
    for key in expired:
        _challenges.pop(key, None)


def issue() -> dict[str, str]:
    now = time.monotonic()
    _purge(now)
    if len(_challenges) >= _MAX_PENDING:
        oldest = next(iter(_challenges))
        _challenges.pop(oldest, None)

    left = secrets.randbelow(9) + 1
    right = secrets.randbelow(9) + 1
    operator = "+" if secrets.randbelow(2) == 0 else "-"
    if operator == "-" and right > left:
        left, right = right, left
    answer = str(left + right if operator == "+" else left - right)
    challenge_id = secrets.token_urlsafe(24)
    _challenges[challenge_id] = (answer, now + _TTL_SECONDS)

    question = f"{left} {operator} {right} = ?"
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="48" viewBox="0 0 160 48">'
        '<rect width="160" height="48" rx="12" fill="#edf7f2"/>'
        '<path d="M8 35 C45 5 105 49 152 14" fill="none" stroke="#8db9a7" stroke-width="1"/>'
        '<path d="M5 13 C48 43 112 3 155 34" fill="none" stroke="#b4cfc2" stroke-width="1"/>'
        f'<text x="80" y="30" text-anchor="middle" font-family="monospace" font-size="20" '
        f'font-weight="600" letter-spacing="2" fill="#245746">{question}</text></svg>'
    )
    return {"captcha_id": challenge_id, "svg": svg}


def consume(challenge_id: str, answer: str) -> bool:
    # 对错都消费，防止拿同一个题目无限试答案
    challenge = _challenges.pop(challenge_id, None)
    if challenge is None:
        return False
    expected, deadline = challenge
    return deadline > time.monotonic() and secrets.compare_digest(expected, answer.strip())
