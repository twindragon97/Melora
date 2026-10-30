-- M22, escenario 8 del paquete de prueba: fuerza la línea de estado de la tarjeta de Last.fm.
-- Sólo instancia local. Crea 1 escucha sin confirmar y 1 descartada para el usuario :usuario,
-- que se pasa con `psql -v usuario=<nombre>`.
-- Si pulsas «Retry anyway», la de prueba llega de verdad a tu perfil de Last.fm.
INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, timestamp_utc, state)
SELECT gen_random_uuid(), id, gen_random_uuid(), 'Melora Prueba', 'Prueba de reintento',
       now() - interval '1 hour', 'unconfirmed'
FROM app_user WHERE username = :'usuario';

INSERT INTO scrobble_outbox (id, user_id, listen_id, timestamp_utc, state, drop_reason, resolved_at)
SELECT gen_random_uuid(), id, gen_random_uuid(), now() - interval '1 hour', 'dropped', 'rejected', now()
FROM app_user WHERE username = :'usuario';
