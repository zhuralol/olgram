from olgram.utils.crypto import Cryptor

TOKEN = "123456789:AAAA-abc123_AbcdEFghijKLMnopqrstu12"


def test_token_encryption_is_stable():
    assert Cryptor("k").encrypt(TOKEN) == (
        "ZoEMdeXFffNcGmTMoWGGdcSHEUqydDVf5jyy2OMHfdW12ZXLLRL9LTMoTWIywTPOFgb+MflkGwe38K5/V/FPHQ==")


def test_decryption_returns_the_original_token():
    cryptor = Cryptor("k")
    assert cryptor.decrypt(cryptor.encrypt(TOKEN)) == TOKEN


def test_signature_is_stable_and_depends_on_the_password():
    """Telegram keeps the signature: if it changes, the updates of every bot are refused"""
    signature = "c964ca72c7d6471b96f460bd96ef226a2ba95e66b5ea3bc16db5472c7e7b1952"
    assert Cryptor("k").sign("webhook:1") == signature
    assert Cryptor("k2").sign("webhook:1") != signature
    assert Cryptor("k").sign("webhook:2") != signature
