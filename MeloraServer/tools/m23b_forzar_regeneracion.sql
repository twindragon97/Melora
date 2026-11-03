-- M23b, escenarios A7 y A9 del paquete de prueba: adelanta la regeneración de los mixes del usuario :usuario,
-- que se pasa con `psql -v usuario=<nombre>`. Sólo instancia local. No borra nada: marca los mixes como vencidos y
-- el worker, en su siguiente barrido (unos 30 s), pasa la demanda a `regeneration` y construye una generación nueva
-- en los turnos siguientes. Lo que suena no se corta: la generación anterior se conserva.
UPDATE mix SET next_due_at = now()
WHERE user_id = (SELECT id FROM app_user WHERE username = :'usuario');
