"""Compatibilidad de los tests con Python 3.10 (la VM de producción).

`unittest.TestCase.enterContext` existe desde Python 3.11; aquí se añade una
versión equivalente cuando falta. `scripts/check.py` lo carga antes de los tests.
"""
import unittest

if not hasattr(unittest.TestCase, "enterContext"):
    def enterContext(self, manager):
        result = type(manager).__enter__(manager)
        self.addCleanup(type(manager).__exit__, manager, None, None, None)
        return result

    unittest.TestCase.enterContext = enterContext
