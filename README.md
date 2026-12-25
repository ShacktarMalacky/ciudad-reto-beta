# Ciudad Reto — prototipo de beta moderada

Aplicación propia inspirada en el patrón de retos sobre un mapa. No usa Darecity, sus marca, datos ni recursos. No es una réplica idéntica.

## Estado comprobado
- El servicio arranca en modo cerrado: la página solicita código; las APIs de retos, comentarios y participación rechazan visitantes no invitados.
- Un administrador emite invitaciones aleatorias de un solo uso (vencen en 7 días por defecto, hasta 30), se almacena solo el hash y la clave se muestra una sola vez al emitirla. Invitaciones no usadas pueden revocarse.
- La invitación entrega una sesión firmada de navegador con acceso hasta su expiración. Esto es acceso cerrado para un piloto pequeño, **no es autenticación de identidad**: compartir el enlace/cookie o borrar cookies y pedir otra invitación sigue siendo posible; no hay usuario, correo verificado, recuperación ni revocación de la sesión ya emitida.
- Hay un mapa Leaflet/OpenStreetMap, retos, cupos, participación, comentarios, reportes y carga de fotos.
- Retos, comentarios y fotos quedan **pendientes** hasta revisión manual; ninguna foto se muestra antes de aprobar tanto la foto como su reto.
- La ubicación del marcador se redondea en la respuesta pública a tres decimales (aprox. cuadricula de 110 m); el texto del lugar que se aprueba sí será público. No publiques domicilios ni lugares sensibles.
- Cookies de visitante firmadas, `HttpOnly`, `SameSite=Strict`, caducidad de 30 días, `Secure` configurable bajo HTTPS; límites básicos por cookie; validación de JSON y origen; cabeceras defensivas y límites de tamaño.
- Fotos rasterizadas JPEG/PNG/WebP de máximo 4 MB, tres por reto; además, 256 MB de almacenamiento total y 32 MB por navegador para este piloto. Se convierten a WebP y se eliminan metadatos como EXIF. No se aceptan SVG ni videos. Se requiere describir la foto y confirmar que no es explícita ni revela datos privados.
- Fotos rechazadas/retiradas se eliminan del almacenamiento; al rechazar u ocultar el reto se retiran también todos sus archivos. Las pendientes solo las puede revisar el administrador mediante API protegida. No hay un detector automático de desnudez o contenido explícito.
- Revisión manual autenticada mediante `ADMIN_TOKEN`; no se devuelve el secreto a la app pública.
- **25 pruebas automatizadas:** 18 de manejadores simulados, tres de integración HTTP real y cuatro de navegador. Las pruebas móviles validan la pantalla de beta cerrada en varios anchos, el rechazo de un código inválido y el ciclo de invitación y moderación: un reto enviado no aparece al público hasta que el administrador lo aprueba, y los visitantes no pueden aprobarlo. No cubren visualmente todo el juego ni sustituyen pruebas en dispositivos reales o una auditoría de seguridad. CI instala Chromium y ejecuta las pruebas HTTP y móviles.

## Límite importante
Esto **todavía no es una beta pública segura**. El acceso por invitación no verifica identidad; los límites por navegador se evaden creando otra sesión. No hay panel web de moderación ni detector automático de contenido explícito: una persona debe revisar cada archivo antes de aprobarlo. No hay apelaciones, pruebas visuales de navegador, políticas legales revisadas, alertas ni restauración de respaldos ensayada. El almacenamiento de archivos del piloto debe ser persistente y privado. No se admiten videos, pagos ni recompensas. Úsalo solo como piloto pequeño bajo supervisión manual; no lo anuncies al público.

## Ejecutar y probar
Requiere Python 3.10+ y Pillow para validar, normalizar y limpiar metadatos de imágenes. Para ejecutar también las pruebas de navegador, instala las dependencias de prueba y Chromium.

    cd projects/ciudad-retos
    export SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
    export ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
    python3 -m pip install -r requirements.txt -r requirements-test.txt
    python3 -m playwright install chromium
    python3 -m unittest discover -s tests -v
    python3 server.py

El servidor queda cerrado al tráfico de la app hasta canjear un código. Para emitirlo, manda `POST /api/admin/invites` con encabezados `Origin: http://localhost:8000`, `Content-Type: application/json` y `Authorization: Bearer $ADMIN_TOKEN`; copia el código de la respuesta una sola vez y envíalo por un canal privado.
Abrir `http://localhost:8000`. El mapa carga Leaflet y teselas en línea desde sus proveedores, no es modo sin conexión. Las peticiones POST requieren origen del mismo sitio y JSON. El conjunto automatizado prueba manejadores, HTTP real y el flujo de invitación en tres anchos móviles mediante Chromium; no sustituye una revisión visual manual en teléfonos.

## Preparar un despliegue de beta
1. No uses el filesystem efímero ni la instancia Free para guardar datos de usuarios. Render documenta que Free pierde archivos locales al reiniciar o dormir; su Postgres Free vence a los 30 días y no incluye backups. Revisa planes/costos actuales antes de crear el servicio.
2. Elige un repositorio **privado** de GitHub para el código y autoriza a Render a leerlo; no se creó ninguno ni hay servicio de Render para este prototipo todavía.
3. Para Render, define `APP_ENV=production`, `COOKIE_SECURE=1`, `SESSION_SECRET` y `ADMIN_TOKEN` con valores criptográficamente aleatorios, cada uno de al menos 32 caracteres. Nunca los subas a Git ni los pongas en el frontend. El servidor se niega a iniciar en production si faltan.
4. `MEDIA_DIR` debe apuntar a un directorio **persistente y privado** fuera de `static`; el piloto limita por defecto todo el almacenamiento de imágenes a 256 MB y cada cookie a 32 MB (`MAX_MEDIA_STORAGE_BYTES` y `MAX_MEDIA_PER_VISITOR_BYTES` permiten ajustar topes). en production el servidor exige configurarlo y rechaza la ruta estática, pero no puede comprobar que el proveedor conserve los archivos. Configura también `DATABASE_PATH` en almacenamiento persistente compatible con SQLite y ejecuta una sola instancia, o migra a un servicio de base de datos. Respalda tanto la base de datos como los archivos y prueba su restauración.
5. Configura un proceso de moderación y monitoreo. Las rutas de moderación por API no sustituyen un panel de administración con usuarios y auditoría.
6. Antes de invitar a más gente o anunciar el sitio: implementar cuentas/autenticación real, moderación accesible y auditada, límites de abuso por IP/proveedor que no dependan solo de cookies, lista clara de retos prohibidos, reportes, privacidad y términos revisados en México, retención/borrado, alertas, restauración ensayada, revisión independiente de seguridad y pruebas completas en navegador/móvil.

## Administrar invitaciones y moderación por API (sin panel web)
Con `ADMIN_TOKEN` guardado como variable de entorno segura, el moderador crea una invitación con `POST /api/admin/invites` (JSON opcional `{"expires_in_seconds":604800}`, límite de 1–30 días) usando `Authorization: Bearer $ADMIN_TOKEN`. La respuesta contiene un código secreto de un solo uso; se muestra una sola vez: entrégalo directamente a una persona probada por un canal privado. No lo subas a GitHub ni lo pegues en reportes o capturas. Para revocar una invitación **no usada**: `POST /api/admin/invites/ID/revoke`. Un uso queda atado a la cookie firmada del navegador hasta el vencimiento; para cerrar una sesión antes, rota `SESSION_SECRET` (esto invalida todas las sesiones y pide reiniciar el servicio).\n\nEl moderador consulta `GET /api/admin/queue` usando el encabezado `Authorization: Bearer $ADMIN_TOKEN`; la cola incluye `images`. Para ver una foto pendiente sin hacerla pública, solicita `GET /api/admin/media/ID` con el token. Aprueba o rechaza con `POST /api/admin/media/ID/approve` o `/reject`; para retirar una foto aprobada, `POST /api/admin/media/ID/hide`. Una foto solo se muestra en `/media/ID` si están aprobados tanto ella como el reto asociado; rechazar u ocultar elimina su archivo. Estos pasos son manuales, no hay panel ni detección automática. Para aprobar un reto: `POST /api/admin/dare/ID/approve`; para ocultarlo: `POST /api/admin/dare/ID/hide`. Para comentarios: `POST /api/admin/comment/ID/approve` o `/reject`. Para resolver un reporte: `POST /api/admin/report/ID/resolve`. Para ver el historial de moderación: `GET /api/admin/audit`. Las transiciones permiten aprobar/rechazar retos, comentarios e imágenes pendientes, ocultar retos aprobados (lo que retira y elimina sus fotos), y resolver reportes abiertos; cada cambio registra tipo, ID, acción, estado anterior/nuevo, actor genérico y fecha (sin texto del contenido ni IP). En operaciones POST se debe enviar también `Origin: https://TU-DOMINIO` y `Content-Type: application/json`. Los IDs salen de la cola. No escribas el token en archivos del repositorio ni lo envíes por chat.

## Mapas
La atribución de OpenStreetMap aparece en el mapa. Sus teselas comunitarias tienen límites y no ofrecen SLA; para una app pública con tráfico, escoger un proveedor apropiado y respetar sus condiciones: https://operations.osmfoundation.org/policies/tiles/ .
