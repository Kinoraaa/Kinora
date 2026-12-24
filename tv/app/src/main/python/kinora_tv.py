"""Une la app de TV con el mismo motor de la app de Windows (engine/kinora_engine.py).

El motor y los proveedores no van sueltos dentro de la app sino en el paquete firmado que
ella descomprime en su carpeta (`code`): así se actualizan sin reinstalar nada.
"""
import os
import sys
import threading
from pathlib import Path

CHECKED = "probado"  # marca de que estos proveedores ya cargaron bien en este televisor


def serve(code, data, port, token, dev):
    """Atiende búsquedas hasta que se cierre el proceso. Falla si los proveedores no sirven aquí."""
    os.environ["KINORA_ENGINE_DATA"] = data
    os.chdir(code)
    sys.path.insert(0, code)
    from engine import kinora_engine

    mark = Path(code) / CHECKED
    if not mark.exists():
        if kinora_engine.probe():
            raise RuntimeError("proveedores")
        mark.write_text("1")
    server = kinora_engine.create(int(port), token, dev=bool(dev))
    # Se cargan ya: si no, la primera búsqueda esperaría por ellos.
    threading.Thread(target=__import__, args=("streams",), daemon=True).start()
    server.serve_forever()
