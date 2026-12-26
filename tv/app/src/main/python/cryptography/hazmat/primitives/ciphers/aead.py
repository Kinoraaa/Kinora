from Cryptodome.Cipher import AES

from cryptography.exceptions import InvalidTag

TAG = 16


class AESGCM:
    def __init__(self, key):
        self.key = bytes(key)
        if len(self.key) not in (16, 24, 32):
            raise ValueError("AESGCM key must be 128, 192, or 256 bits.")

    def _start(self, nonce, extra):
        cipher = AES.new(self.key, AES.MODE_GCM, nonce=bytes(nonce), mac_len=TAG)
        cipher.update(bytes(extra or b""))
        return cipher

    def encrypt(self, nonce, data, associated_data):
        return b"".join(self._start(nonce, associated_data).encrypt_and_digest(bytes(data)))

    def decrypt(self, nonce, data, associated_data):
        data = bytes(data)
        if len(data) < TAG:
            raise InvalidTag
        try:
            return self._start(nonce, associated_data).decrypt_and_verify(data[:-TAG], data[-TAG:])
        except ValueError:
            raise InvalidTag from None
