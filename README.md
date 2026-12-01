# Monitor remoto de fuentes públicas de Supernumerario

Repositorio público autorizado por su titular. Monitor programado dos veces al día; el estado efectivo y las incidencias de cada ejecución constan en `data/status.json`.

- Solo consulta fuentes oficiales públicas de JCyL: comisiones, archivo BOCYL y estadísticas.
- Las evidencias de comisiones y otras fuentes conservan sus copias binarias comprimidas por SHA-256 y versiones fechadas. Para los PDF BOCYL, conserva el enlace oficial, la huella SHA-256 del PDF original y el texto extraído con su propia huella; no guarda el binario. La captura verifica primero la huella del PDF descargado. No lee Gmail ni archivos privados.
- Se ejecuta dos veces al día en un runner estándar gratuito de GitHub. El workflow se niega a ejecutarse en repositorios privados. No utiliza artefactos, cachés facturables, LFS, servicios de IA ni claves de servicios externos.
- Límite de conservación: 256 MB para las evidencias binarias que siguen siendo necesarias. Si se alcanza, registra el fallo y detiene la captura; no activa almacenamiento de pago.
- El BOCYL recupera las ediciones desde su cursor. Un PDF sin texto extraíble, errores de identidad y ediciones extraordinarias no comprobadas retienen el avance. Si un PDF oficial antiguo devuelve 404, el índice conserva el aviso y el texto histórico cuya huella fue verificada.
- Las capturas remotas no equivalen a validar sus efectos jurídicos. El Atlas local contrasta los originales antes de atribuir hechos a plazas.

La ejecución remota permite capturar mientras el ordenador está apagado. La programación gratuita de GitHub puede sufrir retrasos; el registro de continuidad permite recuperar ediciones permanentes del BOCYL.

El Atlas local importa las capturas dentro de su ciclo A0 y vuelve a comprobar las identidades y las huellas antes de mostrarlas. Para BOCYL, valida el índice y la huella del texto sin exigir el binario PDF; comisiones y sus capturas no cambian. Una captura remota no acredita ocupación actual ni el efecto jurídico de una resolución. Un enlace histórico que devuelve 404 se señala como aviso si su original ya está conservado; si falta el original, sigue siendo un error.
