class AES:
    def __init__(self, key):
        self.key = bytes(key)
        if len(self.key) not in (16, 24, 32):
            raise ValueError("Invalid key size for AES.")
