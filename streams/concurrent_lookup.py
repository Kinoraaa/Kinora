"""Carreras pequeñas sobre pools compartidos, sin colas de red ilimitadas."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
import os
from threading import BoundedSemaphore

from streams import cancel


class LookupPool:
    def __init__(self, name, workers):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self._slots = BoundedSemaphore(workers)

    def results(self, lookup, items, *, limit=3, deadline=None, ticks=False):
        """Entrega resultados a medida que llegan. Cerrar el iterador cancela el resto.

        Con `ticks` entrega además None cada 0,1 s sin novedades, para que quien
        espera pueda plantarse sin aguardar al siguiente resultado.
        """
        parent = cancel.current()
        if parent is not None and parent.deadline is not None:
            deadline = min(deadline, parent.deadline) if deadline is not None else parent.deadline
        token = cancel.Token(deadline, parent=parent)
        run = cancel.carry(lookup, token=token)
        queue = deque(items)
        pending = {}
        delivered = False
        try:
            while queue or pending:
                cancel.check()
                if token.cancelled:
                    break
                # Con `ticks` y algo ya entregado, el último va a otro hilo: aquí no se podría dejar.
                if len(queue) == 1 and not pending and not (ticks and delivered):
                    yield run(queue.popleft())
                    break
                while queue and len(pending) < limit and self._slots.acquire(blocking=False):
                    try:
                        future = self._pool.submit(run, queue.popleft())
                    except BaseException:
                        self._slots.release()
                        raise
                    future.add_done_callback(lambda _: self._slots.release())
                    pending[future] = None
                if not pending:
                    # Un resolver hijo puede llamar otro hoster del mismo pool.
                    # Con todos los hilos ocupados, avanzar aquí evita interbloqueo.
                    yield run(queue.popleft())
                    continue
                done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                if ticks and not done:
                    yield None
                for future in tuple(pending):
                    if future in done:
                        del pending[future]
                        delivered = True
                        yield future.result()
        except cancel.ChainCancelled:
            cancel.check()
        finally:
            token.cancel()
            for future in pending:
                future.cancel()

    def first(self, lookup, items, *, limit=3, deadline=None):
        with closing(self.results(lookup, items, limit=limit, deadline=deadline)) as results:
            return next((result for result in results if result), None)


discovery = LookupPool("provider-host", max(1, int(os.environ.get("STREAM_DISCOVERY_WORKERS", "16"))))
probes = LookupPool("provider-probe", max(1, int(os.environ.get("STREAM_VALIDATION_WORKERS", "12"))))
