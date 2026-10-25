# Feedback al usuario en los clientes

Regla pedida por el owner el **2026-10-25**, después de probar M15:

> *«el feedback del usuario es malísimo o nulo, no sé si una canción ahora está primera en la cola o no
> si pincho en ella»*

**Antes de tocar la UI/UX de `MeloraClient`, léase `docs/architecture/ui-feedback-guide.md`.** Esto vale
para cualquier agente o encargo que añada o cambie una acción, un estado o una animación. Cumple su
lista de comprobación (§3) antes de entregar.

Lo esencial, por si sólo se lee esto:

1. Toda acción responde en ≤ 100 ms en el propio control, aunque el servidor no haya contestado.
2. La confirmación por defecto es el cambio visible en el sitio, animado y resaltado. El aviso aparte
   se reserva para lo que no se ve o para ofrecer una acción.
3. Lo optimista nunca se revierte en silencio, y un error deja marca persistente.
4. Una espera nunca se parece a una pausa ni a un fallo.
5. Accesibilidad: anunciar los cambios, no depender sólo del color, y parar las animaciones con
   `disableAnimations` **y** `reduceMotion`.

**Por qué es regla y no sólo memoria:** los encargos de cliente los hacen subagentes, y la memoria del
orquestador no les llega. Lo que está en `.claude/rules/`, sí.
