from Cryptodome.Protocol.DH import import_x25519_private_key, import_x25519_public_key, key_agreement
from Cryptodome.PublicKey import ECC

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


class X25519PublicKey:
    def __init__(self, key):
        self.key = key

    @classmethod
    def from_public_bytes(cls, data):
        return cls(import_x25519_public_key(bytes(data)))

    def public_bytes(self, encoding, format):
        if (encoding, format) != (Encoding.Raw, PublicFormat.Raw):
            raise ValueError("Solo Raw.")
        return self.key.export_key(format="raw")


class X25519PrivateKey:
    def __init__(self, key):
        self.key = key

    @classmethod
    def generate(cls):
        return cls(ECC.generate(curve="Curve25519"))

    @classmethod
    def from_private_bytes(cls, data):
        return cls(import_x25519_private_key(bytes(data)))

    def public_key(self):
        return X25519PublicKey(self.key.public_key())

    def exchange(self, peer_public_key):
        return key_agreement(static_priv=self.key, static_pub=peer_public_key.key, kdf=bytes)
