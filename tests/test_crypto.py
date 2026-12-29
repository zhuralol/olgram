import pytest

from zhugram.settings import DatabaseSettings
from zhugram.utils.crypto import Cryptor

TOKEN = "123456789:AAAA-abc123_AbcdEFghijKLMnopqrstu12"


def test_token_of_an_older_version_is_read():
    old = "ZoEMdeXFffNcGmTMoWGGdcSHEUqydDVf5jyy2OMHfdW12ZXLLRL9LTMoTWIywTPOFgb+MflkGwe38K5/V/FPHQ=="
    assert Cryptor("k").decrypt(old) == TOKEN


def test_saved_tokens_stay_readable():
    """If this fails, every bot in the database is lost: the key or the format has changed"""
    saved = "v2:V1g8+cUBzmhinBo33Pfs7HbxjRn8BwFZa5xpKMpQQccGMtDpgaEK+88umredBvLTMkLNsa27shqGN3pA/Q=="
    assert Cryptor("k").decrypt(saved) == TOKEN
    assert Cryptor("k").encrypt(TOKEN) == saved


def test_decryption_returns_the_original_token():
    encrypted = Cryptor("k").encrypt(TOKEN)

    assert Cryptor("k").decrypt(encrypted) == TOKEN
    assert len(encrypted) <= 200  # the size of the database column


def test_same_token_gives_the_same_ciphertext():
    """The database finds duplicates by it"""
    assert Cryptor("k").encrypt(TOKEN) == Cryptor("k").encrypt(TOKEN)


def test_similar_tokens_have_nothing_in_common():
    first, second = Cryptor("k").encrypt(TOKEN), Cryptor("k").encrypt(TOKEN[:-1] + "3")
    assert first[3:15] != second[3:15]


def test_changed_ciphertext_or_another_password_is_refused():
    encrypted = Cryptor("k").encrypt(TOKEN)
    changed = encrypted[:-6] + ("A" if encrypted[-6] != "A" else "B") + encrypted[-5:]

    with pytest.raises(ValueError):
        Cryptor("k").decrypt(changed)
    with pytest.raises(ValueError):
        Cryptor("k2").decrypt(encrypted)


def test_short_key_is_refused(monkeypatch):
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", "k" * 31)
    with pytest.raises(ValueError, match="too short"):
        DatabaseSettings.cryptor.__wrapped__(DatabaseSettings)


def test_signature_is_stable_and_depends_on_the_password():
    """Telegram keeps the signature: if it changes, the updates of every bot are refused"""
    signature = "c964ca72c7d6471b96f460bd96ef226a2ba95e66b5ea3bc16db5472c7e7b1952"
    assert Cryptor("k").sign("webhook:1") == signature
    assert Cryptor("k2").sign("webhook:1") != signature
    assert Cryptor("k").sign("webhook:2") != signature
