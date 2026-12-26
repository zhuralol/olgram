from olgram.utils.crypto import Cryptor

TOKEN = "123456789:AAAA-abc123_AbcdEFghijKLMnopqrstu12"


def test_token_encryption_is_stable():
    assert Cryptor("k").encrypt(TOKEN) == (
        "ZoEMdeXFffNcGmTMoWGGdcSHEUqydDVf5jyy2OMHfdW12ZXLLRL9LTMoTWIywTPOFgb+MflkGwe38K5/V/FPHQ==")


def test_decryption_returns_the_original_token():
    cryptor = Cryptor("k")
    assert cryptor.decrypt(cryptor.encrypt(TOKEN)) == TOKEN
