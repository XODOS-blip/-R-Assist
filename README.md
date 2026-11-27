# R-Assist

Portal web independiente para recibir y gestionar solicitudes de orientación de jugadores que tienen problemas de acceso a sus cuentas de Roblox.

> R-Assist no pertenece a Roblox ni a Google y no puede recuperar cuentas directamente. Los titulares deben usar el [soporte oficial de Roblox](https://www.roblox.com/support).

## Funciones
- Acceso con Google OAuth o enlace de inicio de sesión por correo.
- Solicitudes con nombre público de usuario, categoría y descripción.
- Panel privado para administradores definidos por `ADMIN_EMAILS`.
- Respuestas y estados visibles para cada usuario.
- Notificaciones por correo a administradores y visitantes (SMTP).
- SQLite, protección CSRF, límites de frecuencia y cabeceras de seguridad.
- Diseño azul adaptable a móviles.

## Panel de administración
- **Buscar y filtrar**: cuadro de búsqueda por usuario de Roblox o correo, y filtro por estado. Los contadores arriba muestran cuántas solicitudes hay por estado.
- **Notas internas**: cada solicitud tiene un campo de nota privada, visible solo en el panel de administración; nunca se envía ni se muestra al usuario.
- **Archivar / restaurar**: oculta una solicitud resuelta de la vista principal sin borrarla; el enlace "Ver archivadas" la muestra de nuevo y permite restaurarla.
- **Eliminar definitivamente**: solo disponible sobre solicitudes ya archivadas (para evitar borrados accidentales) y pide confirmación antes de borrar.

Si vienes de una base de datos (`r_assist.db`) creada con una versión anterior de R-Assist, no hay que hacer nada: al iniciar, la app agrega automáticamente las columnas nuevas que necesita.

## Publicar el código en GitHub
1. Crea un repositorio vacío llamado `R-Assist` en https://github.com/new.
2. Descomprime el ZIP en Termux o en tu ordenador.
3. Abre una terminal dentro de la carpeta del proyecto y ejecuta:

```bash
git init
git add .
git status
git commit -m "Publicar R-Assist"
git branch -M main
git remote add origin https://github.com/TU-USUARIO/R-Assist.git
git push -u origin main
```

Cambia `TU-USUARIO` por tu nombre de usuario de GitHub. Comprueba `git status` antes del commit y verifica que `.env` y archivos `.db` no se incluyan.

## Configuración para desplegar en un hosting
Configura estas variables desde el panel privado del hosting. No las escribas en el código ni las subas a GitHub:

- `APP_SECRET`: secreto aleatorio largo (mínimo 32 caracteres).
- `ADMIN_EMAILS`: correos verificados de administradores separados por comas.
- `PUBLIC_BASE_URL`: URL HTTPS pública.
- `COOKIE_SECURE=true`.
- `GOOGLE_CLIENT_ID` y `GOOGLE_CLIENT_SECRET` (opcionales hasta configurar Google OAuth).
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` para correos.

El comando de inicio para hosting compatible con Procfile es:

```bash
gunicorn -w 2 -b 0.0.0.0:$PORT app:app
```

Usa almacenamiento persistente para `r_assist.db`. Configura Redis para límites de frecuencia en despliegues con varios procesos/instancias.

## Google OAuth
En Google Cloud Console crea credenciales OAuth de tipo Aplicación web. Configura como URI de redirección autorizada:

`https://TU-DOMINIO/auth/google/callback`

Configura el mismo dominio HTTPS en `PUBLIC_BASE_URL`. Guarda el ID y secreto en las variables privadas del hosting.

## Prueba local con Termux
```bash
pkg update -y
pkg install python git -y
pip install -r requirements.txt
export APP_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export ADMIN_EMAILS="tu-correo@gmail.com"
export PUBLIC_BASE_URL="http://127.0.0.1:8080"
export COOKIE_SECURE=false
python app.py
```
Abre `http://127.0.0.1:8080`. Para usar el acceso por correo localmente también debes configurar SMTP y una URL accesible para el enlace.

## Seguridad y límites
- Nunca pedir ni almacenar contraseñas, códigos 2FA, cookies, tokens o códigos de recuperación.
- Los administradores no deben pedir datos secretos ni prometer recuperación.
- El panel solo orienta y deriva al soporte oficial cuando corresponde.
- Antes de abrir el sitio al público, añade política de privacidad, términos, contacto de soporte y un proceso para eliminar datos.
- Configura HTTPS, copias de seguridad protegidas y monitorización.
- No publiques secretos, credenciales ni la base de datos de usuarios.
