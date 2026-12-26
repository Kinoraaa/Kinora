from Cryptodome.Cipher import AES


class CBC:
    block = 16

    def __init__(self, initialization_vector):
        self.vector = bytes(initialization_vector)

    def start(self, key):
        return AES.new(key, AES.MODE_CBC, iv=self.vector)


class ECB:
    block = 16

    def start(self, key):
        return AES.new(key, AES.MODE_ECB)


class CTR:
    block = 1

    def __init__(self, nonce):
        self.nonce = bytes(nonce)

    def start(self, key):
        return AES.new(key, AES.MODE_CTR, nonce=b"", initial_value=self.nonce)
