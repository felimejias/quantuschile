# Buscador del Diario Oficial

El buscador consulta SQLite y FTS5 localmente. Esta versión comparte el mismo módulo y plantilla entre los orígenes del portal. Admite RUT con o sin separadores, nombres sin tildes, razón social y CVE. El estado público verifica el índice y dice hasta qué fecha está disponible el archivo.

## Cobertura y réplica

El publicador registra qué fechas cambiaron en la base de ingesta. Conserva las pruebas de edición aportadas por el descargador y el servicio de recuperación. Cada lote comprimido contiene las publicaciones de una fecha y un hash SHA-256. El destinatario comprueba el hash, aplica los cambios en una transacción SQLite y coteja los identificadores de edición y CVE antes de informar cobertura verificada. Si la fuente detecta una edición que aún no está completa, sigue sirviendo la última cobertura válida e indica que hay publicaciones pendientes. Los cambios de fechas anteriores también quedan registrados. Las eliminaciones requieren conciliación y no se propagan por réplica automática.

- Inicializa el registro en la fuente con `scripts/do_search_editions.py init LIVE STAGE`.
- Publica con `scripts/do_search_editions.py publish LIVE STAGE --raw EDICIONES --recovery STATE`.
- Aplica con `scripts/do_search_editions.py apply LIVE STAGE --remote HOST:STAGE`. Usa `--serve MIRROR` en el origen que distribuya a otra réplica.
- Conserva una instantánea SQLite completa para recuperación. El procedimiento de copia íntegra sigue disponible en `scripts/do_search_replica.py`; coordina la restauración con el temporizador de ediciones y confirma que la instantánea no retroceda en cobertura.

## Versión común y pruebas

`prepare_release.py PORTAL STAGE` prepara la integración sobre la versión activa del portal. Instala el módulo, la plantilla y el archivo estático en sus ubicaciones habituales. Verifica el formulario con CSRF, el CVE de referencia, las búsquedas vacías y `/do/buscador/estado` en cada origen. `scripts/do_search_healthcheck.py` comprueba la cobertura y un CVE desde HTTP y devuelve un fallo si no son correctos. Las comprobaciones de servicio quedan en el registro del nodo.

El botón de Radar conserva el RUT en la pestaña hasta que el formulario local lo usa; no lo envía en la URL ni al contador. Los contadores agregados por fecha y evento están en una base distinta a la del buscador. La confirmación de alta cuenta solo un retorno de pago activo del Diario Oficial asociado a una orden de esa sesión. En el portal que usa el flujo anterior, `do_search_metrics.py METRICS PROJECTION` contabiliza solo pagos ya confirmados para preferencias individuales. Los enlaces de pago genéricos no se atribuyen porque no identifican una orden. No se guardan RUT, nombres ni términos de búsqueda en esos contadores.

`python3 tests/test_do_search_release.py` prueba normalización, rendición de resultados, clasificación de fallos, réplica con CVE pendientes y atribución con órdenes simuladas.
