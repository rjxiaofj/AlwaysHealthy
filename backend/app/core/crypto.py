"""可穿戴令牌的对称加密。

华为 access/refresh token 属于可以直接读取用户健康数据的凭据，不能明文落库。
密钥由 `JWT_SECRET` 派生：换 JWT_SECRET 等于让所有已绑定设备失效，需要重新授权。
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


def _fernet() -> Fernet:
    secret = get_settings().jwt_secret
    digest = hashlib.sha256(f"wearable-token:{secret}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(raw: str) -> str:
    return _fernet().encrypt(raw.encode()).decode()


def decrypt_secret(stored: str) -> str | None:
    """解不开时返回 None，由调用方按“需要重新授权”处理，不把密文当令牌发出去。"""
    try:
        return _fernet().decrypt(stored.encode()).decode()
    except (InvalidToken, ValueError):
        return None