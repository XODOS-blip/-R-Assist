import os, re, sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, request, redirect, url_for, session, flash, render_template, abort
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from authlib.integrations.flask_client import OAuth
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from mailer import send_email

APP_SECRET = os.environ.get("APP_SECRET", "")
if len(APP_SECRET) < 32:
    raise RuntimeError("Configura APP_SECRET con al menos 32 caracteres.")
DATABASE = os.environ.get("DATABASE", "r_assist.db")
ADMIN_EMAILS = [x.strip().lower() for x in os.environ.get("ADMIN_EMAILS", "").split(",") if x.strip()]
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8080").rstrip("/")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=APP_SECRET,
    ADMIN_EMAILS=ADMIN_EMAILS,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=64 * 1024,
)
CSRFProtect(app)
limiter = Limiter(get_remote_address, app=app, default_limits=["120 per hour"], storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"))
oauth = OAuth(app)
google = None
if os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"):
    google = oauth.register(
        name="google",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )
email_tokens = URLSafeTimedSerializer(APP_SECRET, salt="r-assist-email-access")

def db():
    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL,
          display_name TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS requests (
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
          roblox_username TEXT NOT NULL, category TEXT NOT NULL,
          description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pendiente',
          admin_reply TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          admin_note TEXT NOT NULL DEFAULT '',
          archived INTEGER NOT NULL DEFAULT 0,
          FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """)
        # Migración suave para bases de datos creadas con una versión anterior.
        existing_cols = {row["name"] for row in con.execute("PRAGMA table_info(requests)").fetchall()}
        if "admin_note" not in existing_cols:
            con.execute("ALTER TABLE requests ADD COLUMN admin_note TEXT NOT NULL DEFAULT ''")
        if "archived" not in existing_cols:
            con.execute("ALTER TABLE requests ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
init_db()

def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    with db() as con:
        return con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

def login_user(email, display_name):
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        abort(400)
    now = datetime.now(timezone.utc).isoformat()
    with db() as con:
        con.execute(
            "INSERT INTO users(email,display_name,created_at) VALUES(?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET display_name=excluded.display_name",
            (email, (display_name or email)[:100], now),
        )
        row = con.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    session.clear()
    session["uid"] = row["id"]
    session.permanent = True

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not current_user():
            flash("Inicia sesión para continuar.", "info")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped

def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect(url_for("login"))
        if user["email"].lower() not in ADMIN_EMAILS:
            abort(403)
        return fn(*args, **kwargs)
    return wrapped

@app.context_processor
def inject_user():
    return {"nav_user": current_user()}

@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
    return response

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/login")
def login():
    return render_template("login.html", google_ready=bool(google))

@app.route("/auth/google")
@limiter.limit("10 per minute")
def google_login():
    if not google:
        flash("El acceso con Google todavía no está configurado.", "error")
        return redirect(url_for("login"))
    return google.authorize_redirect(url_for("google_callback", _external=True))

@app.route("/auth/google/callback")
def google_callback():
    if not google:
        abort(503)
    token = google.authorize_access_token()
    info = token.get("userinfo") or google.userinfo()
    if not info or not info.get("email") or not info.get("email_verified"):
        flash("Google no pudo verificar el correo.", "error")
        return redirect(url_for("login"))
    login_user(info["email"], info.get("name") or info["email"])
    return redirect(url_for("dashboard"))

@app.route("/auth/email", methods=["POST"])
@limiter.limit("5 per hour")
def email_login():
    email = request.form.get("email", "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        flash("Escribe un correo válido.", "error")
        return redirect(url_for("login"))
    token = email_tokens.dumps(email)
    link = PUBLIC_BASE_URL + url_for("email_verify", token=token)
    sent = send_email(email, "Enlace de acceso a R-Assist",
        f"Este enlace permite iniciar sesión en R-Assist y caduca en 15 minutos:\n\n{link}\n\nSi no lo solicitaste, ignora este mensaje.")
    if sent:
        flash("Si el correo puede recibir mensajes, enviaremos un enlace de acceso.", "success")
    else:
        flash("No se pudo enviar el correo. El administrador debe configurar el servicio SMTP.", "error")
    return redirect(url_for("login"))

@app.route("/verify/<token>")
@limiter.limit("10 per minute")
def email_verify(token):
    try:
        email = email_tokens.loads(token, max_age=900)
    except (BadSignature, SignatureExpired):
        flash("El enlace no es válido o ha caducado.", "error")
        return redirect(url_for("login"))
    login_user(email, email)
    return redirect(url_for("dashboard"))

@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("Has cerrado sesión.", "success")
    return redirect(url_for("index"))

@app.route("/dashboard")
@login_required
def dashboard():
    user = current_user()
    with db() as con:
        items = con.execute(
            "SELECT * FROM requests WHERE user_id=? ORDER BY id DESC", (user["id"],)
        ).fetchall()
    return render_template("dashboard.html", user=user, items=items)

@app.route("/request", methods=["POST"])
@login_required
@limiter.limit("5 per hour")
def create_request():
    username = request.form.get("roblox_username", "").strip()
    category = request.form.get("category", "")
    description = request.form.get("description", "").strip()
    allowed = {"No puedo iniciar sesión", "Correo o teléfono desactualizado", "Cuenta comprometida", "Otro"}
    if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
        flash("El usuario debe tener entre 3 y 20 caracteres (letras, números o _).", "error")
        return redirect(url_for("dashboard"))
    if category not in allowed or not 10 <= len(description) <= 1500:
        flash("Revisa la categoría y la descripción (10–1500 caracteres).", "error")
        return redirect(url_for("dashboard"))
    if re.search(r"(?i)(contraseña|password|código|cookie|token)\s*[:=]", description):
        flash("No incluyas contraseñas, códigos, cookies ni tokens.", "error")
        return redirect(url_for("dashboard"))
    user = current_user()
    now = datetime.now(timezone.utc).isoformat()
    with db() as con:
        con.execute(
            "INSERT INTO requests(user_id,roblox_username,category,description,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (user["id"], username, category, description, now, now),
        )
    for admin_email in ADMIN_EMAILS:
        send_email(admin_email, "Nueva solicitud en R-Assist",
                   f"Se recibió una nueva solicitud de {username}. Entra al panel privado para revisarla.")
    flash("Solicitud enviada. Podrás consultar aquí las respuestas.", "success")
    return redirect(url_for("dashboard"))

VALID_STATUS = ["Pendiente", "En revisión", "Necesitamos información", "Orientado a soporte oficial", "Cerrado"]

@app.route("/admin")
@admin_required
def admin():
    q = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "")
    show_archived = request.args.get("archived") == "1"
    conditions = ["requests.archived = ?"]
    params = [1 if show_archived else 0]
    if status_filter in VALID_STATUS:
        conditions.append("requests.status = ?")
        params.append(status_filter)
    if q:
        conditions.append("(requests.roblox_username LIKE ? OR users.email LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like])
    where = " AND ".join(conditions)
    with db() as con:
        items = con.execute(
            "SELECT requests.*,users.email,users.display_name FROM requests "
            "JOIN users ON users.id=requests.user_id WHERE " + where +
            " ORDER BY requests.id DESC",
            params,
        ).fetchall()
        counts = con.execute(
            "SELECT status, COUNT(*) AS n FROM requests WHERE archived = ? GROUP BY status",
            (1 if show_archived else 0,),
        ).fetchall()
    return render_template(
        "admin.html", items=items, statuses=VALID_STATUS, q=q,
        status_filter=status_filter, show_archived=show_archived, counts=counts,
    )

@app.route("/admin/reply/<int:req_id>", methods=["POST"])
@admin_required
def reply(req_id):
    status = request.form.get("status", "")
    reply_text = request.form.get("reply", "").strip()
    note = request.form.get("note", "").strip()
    valid_status = {"En revisión", "Necesitamos información", "Orientado a soporte oficial", "Cerrado"}
    if status not in valid_status or not 5 <= len(reply_text) <= 1200:
        flash("Selecciona un estado válido y escribe una respuesta de 5–1200 caracteres.", "error")
        return redirect(url_for("admin"))
    if len(note) > 1200:
        flash("La nota interna no puede superar 1200 caracteres.", "error")
        return redirect(url_for("admin"))
    with db() as con:
        row = con.execute(
            "SELECT users.email,requests.roblox_username FROM requests JOIN users ON users.id=requests.user_id WHERE requests.id=?",
            (req_id,),
        ).fetchone()
        if not row:
            abort(404)
        con.execute(
            "UPDATE requests SET status=?,admin_reply=?,admin_note=?,updated_at=? WHERE id=?",
            (status, reply_text, note, datetime.now(timezone.utc).isoformat(), req_id),
        )
    send_email(row["email"], "Hay una respuesta nueva en R-Assist",
               f"Tu solicitud sobre {row['roblox_username']} tiene una respuesta.\n\nEntra a R-Assist para consultarla.")
    flash("Respuesta guardada y notificación enviada si el correo está configurado.", "success")
    return redirect(url_for("admin"))

@app.route("/admin/archive/<int:req_id>", methods=["POST"])
@admin_required
def archive(req_id):
    with db() as con:
        row = con.execute("SELECT archived FROM requests WHERE id=?", (req_id,)).fetchone()
        if not row:
            abort(404)
        new_value = 0 if row["archived"] else 1
        con.execute(
            "UPDATE requests SET archived=?,updated_at=? WHERE id=?",
            (new_value, datetime.now(timezone.utc).isoformat(), req_id),
        )
    flash("Solicitud archivada." if new_value else "Solicitud restaurada.", "success")
    return redirect(url_for("admin", archived="1" if new_value else None))

@app.route("/admin/delete/<int:req_id>", methods=["POST"])
@admin_required
def delete_request(req_id):
    with db() as con:
        row = con.execute("SELECT archived FROM requests WHERE id=?", (req_id,)).fetchone()
        if not row:
            abort(404)
        if not row["archived"]:
            flash("Archiva la solicitud antes de eliminarla, para evitar borrados por error.", "error")
            return redirect(url_for("admin"))
        con.execute("DELETE FROM requests WHERE id=?", (req_id,))
    flash("Solicitud eliminada definitivamente.", "success")
    return redirect(url_for("admin", archived="1"))

@app.errorhandler(403)
def forbidden(error):
    return render_template("error.html", code=403, message="No tienes permisos de administrador."), 403

@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", code=404, message="No encontramos esa página."), 404

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), debug=False)
