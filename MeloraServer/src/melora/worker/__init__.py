"""Bucle del worker.

Ni una importación del framework web (ADR-0010 §1.4, §2.3). El worker no
sirve HTTP y no comparte proceso con Uvicorn.
"""
