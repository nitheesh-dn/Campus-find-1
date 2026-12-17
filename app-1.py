import os
import sqlite3
from flask import Flask, request, redirect, session
from markupsafe import escape as e
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = "change-this-key"
DB = os.environ.get("CAMPUSFIND_DB", "campusfind.db")
UPLOADS = os.path.join("static", "uploads")


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE,
            password TEXT, role TEXT DEFAULT 'student');
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, user_id INTEGER,
            kind TEXT, title TEXT, category TEXT, place TEXT, description TEXT,
            photo TEXT, status TEXT DEFAULT 'open');
        CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY, item_id INTEGER,
            user_id INTEGER, status TEXT DEFAULT 'pending');""")


def score(a, b):
    s = 0
    if a["category"] == b["category"]:
        s += 2
    if a["place"].lower() == b["place"].lower():
        s += 2
    s += len(set(a["title"].lower().split()) & set(b["title"].lower().split()))
    return s


STYLE = """<meta name="viewport" content="width=device-width, initial-scale=1"><style>
body{font-family:Arial,sans-serif;max-width:760px;margin:0 auto;padding:0 16px;color:#222}
nav{background:#1F3A6E;padding:12px 16px;margin:0 -16px 20px}
nav b{color:#fff;font-size:20px;margin-right:14px}nav a{color:#fff;margin-right:12px;text-decoration:none}
input,select{padding:8px;margin:4px 0 10px;width:100%;box-sizing:border-box;border:1px solid #aaa;border-radius:6px}
button{background:#C9A227;border:0;padding:10px 20px;border-radius:6px;font-weight:bold;cursor:pointer}
.card{background:#E2EAF7;border-left:5px solid #1F3A6E;padding:10px 14px;margin:10px 0;border-radius:6px}
</style>"""


def page(body):
    return (STYLE + "<nav><b>CampusFind</b><a href='/'>Home</a><a href='/report'>Report</a>"
            "<a href='/search'>Search</a><a href='/login'>Login</a></nav>" + body)


@app.route("/")
def home():
    rows = db().execute(
        "SELECT * FROM items WHERE status='open' ORDER BY id DESC LIMIT 10"
    ).fetchall()
    return page("<h3>Recent items</h3>" + "".join(
        f"<div class='card'>[{e(r['kind'])}] <a href='/item/{r['id']}'>{e(r['title'])}</a> - "
        f"{e(r['place'])}</div>" for r in rows
    ))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        try:
            with db() as c:
                c.execute(
                    "INSERT INTO users(email,password) VALUES(?,?)",
                    (request.form["email"],
                     generate_password_hash(request.form["password"]))
                )
        except sqlite3.IntegrityError:
            return page("Email already registered.")
        return redirect("/login")
    return page("<form method=post>Email<input name=email>Password"
                "<input name=password type=password><button>Register</button></form>")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute(
            "SELECT * FROM users WHERE email=?", (request.form["email"],)
        ).fetchone()
        if u and check_password_hash(u["password"], request.form["password"]):
            session["uid"], session["role"] = u["id"], u["role"]
            return redirect("/")
        return page("Wrong email or password.")
    return page("<form method=post>Email <input name=email> Password <input name=password "
                "type=password><button>Login</button></form><a href='/register'>Register</a>")


@app.route("/report", methods=["GET", "POST"])
def report():
    if "uid" not in session:
        return redirect("/login")
    if request.method == "POST":
        f, photo = request.files.get("photo"), ""
        if f and f.filename:
            os.makedirs(UPLOADS, exist_ok=True)
            photo = os.path.basename(f.filename)
            f.save(os.path.join(UPLOADS, photo))
        with db() as c:
            cur = c.execute(
                "INSERT INTO items(user_id,kind,title,category,place,description,photo) "
                "VALUES(?,?,?,?,?,?,?)",
                (session["uid"], request.form["kind"], request.form["title"],
                 request.form["category"], request.form["place"],
                 request.form["description"], photo)
            )
        return redirect(f"/item/{cur.lastrowid}")
    return page("<form method=post enctype=multipart/form-data>Type <select name=kind>"
                "<option>lost</option><option>found</option></select> Title <input name=title> "
                "Category <input name=category> Place <input name=place> Description "
                "<input name=description> Photo <input type=file name=photo>"
                "<button>Submit</button></form>")


@app.route("/search")
def search():
    q = "%" + request.args.get("q", "") + "%"
    rows = db().execute(
        "SELECT * FROM items WHERE status='open' AND "
        "(title LIKE ? OR description LIKE ? OR category LIKE ?)",
        (q, q, q)
    ).fetchall()
    return page("<form>Search <input name=q><button>Go</button></form>" + "".join(
        f"<div class='card'><a href='/item/{r['id']}'>{e(r['title'])}</a> "
        f"({e(r['kind'])}, {e(r['place'])})</div>" for r in rows
    ))


@app.route("/item/<int:item_id>")
def item(item_id):
    c = db()
    it = c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    opposite = "found" if it["kind"] == "lost" else "lost"
    others = c.execute(
        "SELECT * FROM items WHERE kind=? AND status='open'", (opposite,)
    ).fetchall()
    ranked = sorted(((score(it, o), o) for o in others), key=lambda t: -t[0])
    matches = [(s, o) for s, o in ranked if s >= 2]
    body = (f"<h3>{e(it['title'])} ({e(it['kind'])})</h3>"
            f"<p>{e(it['place'])} - {e(it['description'])}</p><h4>Possible matches</h4>")
    body += "".join(
        f"<div class='card'>{e(o['title'])} at {e(o['place'])} (score {s})</div>"
        for s, o in matches
    ) or "None yet."
    body += f"<form method=post action='/claim/{item_id}'><button>Claim this item</button></form>"
    return page(body)


@app.route("/claim/<int:item_id>", methods=["POST"])
def claim(item_id):
    if "uid" not in session:
        return redirect("/login")
    with db() as c:
        c.execute(
            "INSERT INTO claims(item_id,user_id) VALUES(?,?)",
            (item_id, session["uid"])
        )
    return page("Claim sent. The admin will review it.")


@app.route("/admin")
def admin():
    if session.get("role") != "admin":
        return page("Admin only."), 403
    rows = db().execute(
        "SELECT * FROM claims WHERE status='pending'"
    ).fetchall()
    return page("".join(
        f"<div class='card'>Claim {r['id']} for item {r['item_id']} "
        f"<a href='/approve/{r['id']}'>Approve</a></div>" for r in rows
    ) or "No pending claims.")


@app.route("/approve/<int:claim_id>")
def approve(claim_id):
    if session.get("role") != "admin":
        return page("Admin only."), 403
    with db() as c:
        row = c.execute(
            "SELECT item_id FROM claims WHERE id=?", (claim_id,)
        ).fetchone()
        c.execute(
            "UPDATE claims SET status='approved' WHERE id=?", (claim_id,)
        )
        c.execute(
            "UPDATE items SET status='closed' WHERE id=?", (row["item_id"],)
        )
    return redirect("/admin")


init_db()
if __name__ == "__main__":
    app.run(debug=True)
