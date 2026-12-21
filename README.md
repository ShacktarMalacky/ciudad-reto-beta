# Ciudad Reto — prototipo de beta moderada

Aplicación propia inspirada en el patrón de retos sobre un mapa. No usa Darecity, sus marca, datos ni recursos. No es una réplica idéntica.

## Estado comprobado
- El servicio arranca en modo cerrado: la página solicita código; las APIs de retos, comentarios y participación rechazan visitantes no invitados.
- Un administrador emite invitaciones aleatorias de un solo uso (vencen en 7 días por defecto, hasta 30), se almacena solo el hash y la clave se muestra una sola vez al emitirla. Invitaciones no usadas pueden revocarse.
- La invitación entrega una sesión firmada de navegador con acceso hasta su expiración. Esto es acceso cerrado para un piloto pequeño, **no es autenticación de identidad**: compartir el enlace/cookie o borrar cookies y pedir otra invitación sigue siendo posible; no hay usuario, correo verificado, recuperación ni revocación de la sesión ya emitida.
- Hay un mapa Leaflet/OpenStreetMap, retos, cupos, participación, comentarios y reportes.
- Retos y comentarios nuevos quedan **pendientes**; no se muestran hasta que un administrador los apruebe.
- La ubicación del marcador se redondea en la respuesta pública a tres decimales (aprox. cuadricula de 110 m); el texto del lugar que se aprueba sí será público. No publiques domicilios ni lugares sensibles.
- Cookies de visitante firmadas, `HttpOnly`, `SameSite=Strict`, caducidad de 30 días, `Secure` configurable bajo HTTPS; límites básicos por cookie; validación de JSON y origen; cabeceras defensivas y límites de tamaño.
- Revisión manual autenticada mediante `ADMIN_TOKEN`; no se devuelve el secreto a la app pública.
- **Quince pruebas automatizadas:** trece de manejadores simulados y dos de integración HTTP real (canje, cookie, creación pendiente, bloqueo entre navegadores y rechazo de otro origen). No equivalen a una prueba visual completa de navegador/móvil ni a una auditoría de seguridad.

## Límite importante
Esto **todavía no es una beta pública segura**. El acceso de invitación limita un piloto pequeño, pero no verifica identidad: no hay cuentas, correo verificado, recuperación ni revocación individual de una sesión ya canjeada. Los límites por navegador se pueden evadir creando otra sesión. No hay panel web de moderación, herramienta de apelaciones, cobertura de pruebas en navegador, políticas legales revisadas, alertas operativas ni restauración de respaldo ensayada. No se admiten pagos ni recompensas. Úsalo solo como piloto pequeño con supervisión manual; no lo anuncies al público.

## Ejecutar y probar
Requiere Python 3.10+; no hay dependencias externas para el servidor.

    cd projects/ciudad-retos
    export SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
    export ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
    python3 -m unittest discover -s tests -v
    python3 server.py

El servidor queda cerrado al tráfico de la app hasta canjear un código. Para emitirlo, manda `POST /api/admin/invites` con encabezados `Origin: http://localhost:8000`, `Content-Type: application/json` y `Authorization: Bearer $ADMIN_TOKEN`; copia el código de la respuesta una sola vez y envíalo por un canal privado.
Abrir `http://localhost:8000`. El mapa carga Leaflet y teselas en línea desde sus proveedores, no es modo sin conexión. Las peticiones POST requieren origen del mismo sitio y JSON. El conjunto automatizado prueba la app por manejadores y por HTTP real, pero no prueba renderizado visual ni comportamiento en navegadores móviles.

## Preparar un despliegue de beta
1. No uses el filesystem efímero ni la instancia Free para guardar datos de usuarios. Render documenta que Free pierde archivos locales al reiniciar o dormir; su Postgres Free vence a los 30 días y no incluye backups. Revisa planes/costos actuales antes de crear el servicio.
2. Elige un repositorio **privado** de GitHub para el código y autoriza a Render a leerlo; no se creó ninguno ni hay servicio de Render para este prototipo todavía.
3. Para Render, define `APP_ENV=production`, `COOKIE_SECURE=1`, `SESSION_SECRET` y `ADMIN_TOKEN` con valores criptográficamente aleatorios, cada uno de al menos 32 caracteres. Nunca los subas a Git ni los pongas en el frontend. El servidor se niega a iniciar en production si faltan.
4. Usa almacenamiento persistente compatible con SQLite y una sola instancia para el piloto, o migra a PostgreSQL antes de escalar. Configura el respaldo y prueba una restauración.
5. Configura un proceso de moderación y monitoreo. Las rutas de moderación por API no sustituyen un panel de administración con usuarios y auditoría.
6. Antes de invitar a más gente o anunciar el sitio: implementar cuentas/autenticación real, moderación accesible y auditada, límites de abuso por IP/proveedor que no dependan solo de cookies, lista clara de retos prohibidos, reportes, privacidad y términos revisados en México, retención/borrado, alertas, restauración ensayada, revisión independiente de seguridad y pruebas completas en navegador/móvil.

## Administrar invitaciones y moderación por API (sin panel web)
Con `ADMIN_TOKEN` guardado como variable de entorno segura, el moderador crea una invitación con `POST /api/admin/invites` (JSON opcional `{"expires_in_seconds":604800}`, límite de 1–30 días) usando `Authorization: Bearer $ADMIN_TOKEN`. La respuesta contiene un código secreto de un solo uso; se muestra una sola vez: entrégalo directamente a una persona probada por un canal privado. No lo subas a GitHub ni lo pegues en reportes o capturas. Para revocar una invitación **no usada**: `POST /api/admin/invites/ID/revoke`. Un uso queda atado a la cookie firmada del navegador hasta el vencimiento; para cerrar una sesión antes, rota `SESSION_SECRET` (esto invalida todas las sesiones y pide reiniciar el servicio).\n\nEl moderador consulta `GET /api/admin/queue` usando el encabezado `Authorization: Bearer $ADMIN_TOKEN`. Para aprobar un reto: `POST /api/admin/dare/ID/approve`; para ocultarlo: `POST /api/admin/dare/ID/hide`. Para comentarios: `POST /api/admin/comment/ID/approve` o `/reject`. Para resolver un reporte: `POST /api/admin/report/ID/resolve`. Para ver el historial de moderación: `GET /api/admin/audit`. Las transiciones solo permiten aprobar/rechazar contenido pendiente, ocultar contenido aprobado y resolver reportes abiertos; cada cambio registra tipo, ID, acción, estado anterior/nuevo, actor genérico y fecha (sin texto del contenido ni IP). En operaciones POST se debe enviar también `Origin: https://TU-DOMINIO` y `Content-Type: application/json`. Los IDs salen de la cola. No escribas el token en archivos del repositorio ni lo envíes por chat.

## Mapas
La atribución de OpenStreetMap aparece en el mapa. Sus teselas comunitarias tienen límites y no ofrecen SLA; para una app pública con tráfico, escoger un proveedor apropiado y respetar sus condiciones: https://operations.osmfoundation.org/policies/tiles/ .
