# QUA-DO-RESILIENCE-001

Registro de cambios de producción del 9 de diciembre de 2026, America/Santiago.

El parche usa directorios oracle/, azure/ y physical/ porque los tres despliegues tienen versiones diferentes. No aplicar un app.py de un nodo a otro. Verificar el SHA-256 anterior del manifest antes de aplicar cada archivo; guardar copia y comparar el SHA posterior. Los archivos nuevos tienen before=null. Los archivos completos y las evidencias operacionales permanecen en el expediente privado del workspace y en los respaldos de cada nodo.

Cambios: calendario oficial por fecha con ediciones extraordinarias; recuperación limitada y con bloqueo; verificación de transferencia antes de borrar origen; eliminación del envío directo que eludía el despachador; latido autenticado; telemetría real y panel protegido; respaldo coherente SQLite y restauración de lectura compatible con WAL, sin promover un segundo escritor financiero.

Validación: 27 pruebas iniciales y 7 adicionales aprobadas localmente y en el servidor físico; restauración real en Azure, integridad SQLite y SHA; publicación extraordinaria recuperada; controles de acceso HTTP y renderizado estricto del panel. Sin mensajes de prueba ni fallos deliberados en producción.

Limitaciones: observación de siete días pendiente; promoción financiera de Azure no habilitada; tres referencias del proveedor pendientes de conciliación por discrepancia de cuenta. No se ha acreditado disponibilidad mensual ni failover de cobros.
