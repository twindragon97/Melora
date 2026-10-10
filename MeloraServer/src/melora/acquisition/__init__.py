"""Adquisición de audio: la cola de descargas y su worker (M13, ADR-0005).

Es la única parte de Melora con trabajo largo, hostil y **compartido entre
usuarios**. De ahí las dos reglas que gobiernan el módulo entero:

- Un job por `(track_id, variant_key)`, N solicitantes. Dos usuarios que piden
  la misma canción convergen en el mismo trabajo y ninguno sabe del otro
  (D-09, D-34, D-83).
- Todo sobrevive a un reinicio, porque el estado vive en PostgreSQL y no en la
  memoria del proceso. Es exactamente lo que Downtify no hace.
"""
