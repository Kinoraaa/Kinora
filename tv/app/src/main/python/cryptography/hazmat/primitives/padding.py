class PKCS7:
    def __init__(self, block_size):
        self.size = block_size // 8

    def padder(self):
        return _Whole(self._pad)

    def unpadder(self):
        return _Whole(self._unpad)

    def _pad(self, data):
        extra = self.size - len(data) % self.size
        return data + bytes([extra]) * extra

    def _unpad(self, data):
        extra = data[-1] if data else 0
        if len(data) % self.size or not 1 <= extra <= self.size or data[-extra:] != bytes([extra]) * extra:
            raise ValueError("Invalid padding bytes.")
        return data[:-extra]


class _Whole:
    """Guarda todo y lo entrega al final: el resultado de update() + finalize() es el mismo."""

    def __init__(self, work):
        self.work, self.data = work, b""

    def update(self, data):
        self.data += bytes(data)
        return b""

    def finalize(self):
        return self.work(self.data)
