# Réplica del buscador del Diario Oficial

El buscador público consulta una base SQLite local con el índice `publicaciones_fts`. El motor de ingesta publica una copia coherente y los servidores web actualizan sus bases locales. Pueden servir búsquedas con la última copia aplicada aunque la ingesta no esté disponible.

El 10 de diciembre de 2026, Oracle carecía del índice y el origen público respondía con datos que terminaban el 24 de noviembre. La copia de recuperación tenía 150.730 publicaciones entre el 22 de enero y el 9 de diciembre. Se conservó una copia anterior al cambio en cada destino.

`scripts/do_search_replica.py snapshot LIVE ARCHIVE` publica una copia solo cuando cambia la fuente. `scripts/do_search_replica.py sync LIVE ARCHIVE --remote HOST:ARCHIVE` recibe la copia con rsync y la aplica con la API de respaldo de SQLite. La aplicación conserva el archivo activo y sus lectores. La tarea rechaza una copia que pierda publicaciones o retroceda en cobertura.

En un portal que todavía carezca de la ruta, instala `do_search_route.py` en la raíz de la aplicación y `templates/buscador_do.html` en su directorio de plantillas. Registra la ruta con `register_do_search(app)` en el arranque. El portal que ya tiene una ruta propia mantiene su implementación. Antes de activar la ruta, verifica la búsqueda del CVE 2916629 con fecha 2026-12-09.

Para revertir una restauración, detén el temporizador de ese destino y recupera su copia anterior con la API de respaldo de SQLite. Comprueba el resultado desde el portal antes de volver a habilitar el temporizador.
