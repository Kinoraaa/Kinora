from cryptography.hazmat.primitives.ciphers import algorithms, modes


class Cipher:
    def __init__(self, algorithm, mode, backend=None):
        self.algorithm, self.mode = algorithm, mode
        self.mode.start(self.algorithm.key)  # clave o vector de otro tamaño: falla ya

    def encryptor(self):
        return _Context(self.mode.start(self.algorithm.key).encrypt, self.mode.block)

    def decryptor(self):
        return _Context(self.mode.start(self.algorithm.key).decrypt, self.mode.block)


class _Context:
    def __init__(self, work, block):
        self.work, self.block, self.rest = work, block, b""

    def update(self, data):
        data = self.rest + bytes(data)
        size = len(data) - len(data) % self.block
        self.rest = data[size:]
        return self.work(data[:size]) if size else b""

    def finalize(self):
        if self.rest:
            raise ValueError("The length of the provided data is not a multiple of the block length.")
        return b""
