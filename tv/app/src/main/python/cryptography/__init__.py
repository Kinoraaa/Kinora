"""Los nombres de `cryptography` que usan los proveedores, hechos con pycryptodomex.

La versión de `cryptography` para ARM de 32 bits llama a una función que muchos televisores ya no
traen (kuser_helper) y cierra el motor. Aquí está solo lo que se usa; si un proveedor necesita algo
más, desktop/build.py avisa al publicar y se añade en este paquete.
"""
