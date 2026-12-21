# Ciudad Reto — prototipo de beta moderada

Aplicación propia inspirada en el patrón de retos sobre un mapa. No usa Darecity, sus marca, datos ni recursos. No es una réplica idéntica.

## Estado comprobado
- Hay un mapa Leaflet/OpenStreetMap, retos, cupos, participación, comentarios y reportes.
- Retos y comentarios nuevos quedan **pendientes**; no se muestran hasta que un administrador los apruebe.
- La ubicación del marcador se redondea en la respuesta pública a tres decimales (aprox. cuadricula de 110 m); el texto del lugar que se aprueba sí será público. No publiques domicilios ni lugares sensibles.
- Cookies de visitante firmadas, `HttpOnly`, `SameSite=Strict`, caducidad de 30 días, `Secure` configurable bajo HTTPS; límites básicos por cookie; validación de JSON y origen; cabeceras defensivas y límites de tamaño.
- Revisión manual autenticada mediante `ADMIN_TOKEN`; no se devuelve el secreto a la app pública.
- **Ocho pruebas** de manejadores HTTP simulados, incluidos cupos simultáneos, revisión, reportes, validación y rechazo de orígenes cruzados. No equivalen a una prueba completa de navegador ni a una auditoría de seguridad.

## Límite importante
Esto **todavía no es una beta pública segura**. No hay cuentas verificadas, recuperar cuenta, identidad persistente ni acceso cerrado por invitación. Los límites ligados a una cookie se pueden evadir borrándola. No hay panel web de moderación, herramienta para responder a apelaciones, pruebas automáticas de interfaz, políticas legales revisadas, alertas operativas ni recuperación de respaldos ensayada. No se admiten pagos ni recompensas. Úsalo solo como piloto pequeño con supervisión manual, después de cerrar esas brechas.

## Ejecutar y probar
Requiere Python 3.10+; no hay dependencias externas para el servidor.

    cd projects/ciudad-retos
    python3 -m unittest discover -s tests -v
    python3 server.py

Abrir `http://localhost:8000`. El mapa carga Leaflet y teselas en línea desde sus proveedores, no es modo sin conexión. Las peticiones POST requieren origen del mismo sitio y JSON.

## Preparar un despliegue de beta
1. No uses el filesystem efímero ni la instancia Free para guardar datos de usuarios. Render documenta que Free pierde archivos locales al reiniciar o dormir; su Postgres Free vence a los 30 días y no incluye backups. Revisa planes/costos actuales antes de crear el servicio.
2. Elige un repositorio **privado** de GitHub para el código y autoriza a Render a leerlo; no se creó ninguno ni hay servicio de Render para este prototipo todavía.
3. Para Render, define `APP_ENV=production`, `COOKIE_SECURE=1`, `SESSION_SECRET` y `ADMIN_TOKEN` con valores criptográficamente aleatorios, cada uno de al menos 32 caracteres. Nunca los subas a Git ni los pongas en el frontend. El servidor se niega a iniciar en production si faltan.
4. Usa almacenamiento persistente compatible con SQLite y una sola instancia para el piloto, o migra a PostgreSQL antes de escalar. Configura el respaldo y prueba una restauración.
5. Configura un proceso de moderación y monitoreo. Las rutas de moderación por API no sustituyen un panel de administración con usuarios y auditoría.
6. Antes de invitar público: implementar cuentas/autenticación, cerrar acceso por invitación, rate-limit que no dependa solo de cookies, lista de retos prohibidos y proceso de reportes, privacidad y términos revisados en México, política de retención/borrado, revisión de seguridad y prueba completa en navegador/móvil.

## Moderar mediante API (sin panel web)
Con `ADMIN_TOKEN` guardado como variable de entorno segura, el moderador consulta `GET /api/admin/queue` usando el encabezado `Authorization: Bearer $ADMIN_TOKEN`. Para aprobar un reto: `POST /api/admin/dare/ID/approve`; para ocultarlo: `POST /api/admin/dare/ID/hide`. Para comentarios: `POST /api/admin/comment/ID/approve` o `/reject`. Para resolver un reporte: `POST /api/admin/report/ID/resolve`. Para ver el historial de moderación: `GET /api/admin/audit`. Las transiciones solo permiten aprobar/rechazar contenido pendiente, ocultar contenido aprobado y resolver reportes abiertos; cada cambio registra tipo, ID, acción, estado anterior/nuevo, actor genérico y fecha (sin texto del contenido ni IP). En operaciones POST se debe enviar también `Origin: https://TU-DOMINIO` y `Content-Type: application/json`. Los IDs salen de la cola. No escribas el token en archivos del repositorio ni lo envíes por chat.

## Mapas
La atribución de OpenStreetMap aparece en el mapa. Sus teselas comunitarias tienen límites y no ofrecen SLA; para una app pública con tráfico, escoger un proveedor apropiado y respetar sus condiciones: https://operations.osmfoundation.org/policies/tiles/ .
