import base64
import hashlib
import hmac
from Crypto.Cipher import AES

_PREFIX = "v2:"
_TAG_SIZE = 16


class Cryptor:
    """
    Tokens are encrypted with AES-SIV: a changed or foreign ciphertext is refused. The same token always gives the same
    ciphertext, because the database looks for duplicates by it
    """

    def __init__(self, password: str):
        self._password = password.encode("utf-8")
        # The salt keeps the old name of the project: with another one the saved tokens cannot be read
        self._key = hashlib.scrypt(self._password, salt=b"olgram bot tokens", n=2 ** 14, r=8, p=1, dklen=64)

    def encrypt(self, data: str) -> str:
        if data.startswith(" "):
            raise ValueError("Data should not start with space!")
        ciphertext, tag = AES.new(self._key, AES.MODE_SIV).encrypt_and_digest(data.encode("utf-8"))
        return _PREFIX + base64.b64encode(tag + ciphertext).decode("utf-8")

    def decrypt(self, data: str) -> str:
        if not data.startswith(_PREFIX):
            return self._decrypt_old(data)
        raw = base64.b64decode(data[len(_PREFIX):], validate=True)
        tag, ciphertext = raw[:_TAG_SIZE], raw[_TAG_SIZE:]
        return AES.new(self._key, AES.MODE_SIV).decrypt_and_verify(ciphertext, tag).decode("utf-8")

    def _decrypt_old(self, data: str) -> str:
        """Tokens from a database of Zhugram 0.8 and older"""
        cipher = AES.new(self._password.rjust(32)[:32], AES.MODE_ECB)
        return cipher.decrypt(base64.b64decode(data.encode("utf-8"))).decode("utf-8").lstrip()

    def sign(self, data: str) -> str:
        """HMAC-SHA256 in hex: nobody can compute it without the password"""
        return hmac.new(self._password, data.encode("utf-8"), hashlib.sha256).hexdigest()
