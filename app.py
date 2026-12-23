import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                    session, flash, g, send_from_directory, jsonify, abort)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads", "notes")
ALLOWED_EXTENSIONS = {"pdf", "doc", "docx", "ppt", "pptx", "txt", "png", "jpg", "jpeg"}

app = Flask(__name__)
app.secret_key = "edunexa-dev-secret-key-change-in-production"
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB
load_dotenv()

MAIL_USERNAME = os.getenv("MAIL_USERNAME")
MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
def send_email(to_email, subject, message):
    if not to_email:
        return False

    try:
        msg = MIMEMultipart()
        msg["From"] = MAIL_USERNAME
        msg["To"] = to_email
        msg["Subject"] = subject

        msg.attach(MIMEText(message, "plain"))

        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(MAIL_USERNAME, MAIL_PASSWORD)
            server.send_message(msg)

        print(f"Email sent successfully to {to_email}")
        return True

    except Exception as e:
        print("Email error:", e)
        return False


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def query_db(query, args=(), one=False):
    cur = get_db().execute(query, args)
    rv = cur.fetchall()
    cur.close()
    return (rv[0] if rv else None) if one else rv


def exec_db(query, args=()):
    db = get_db()
    cur = db.execute(query, args)
    db.commit()
    lastrowid = cur.lastrowid
    cur.close()
    return lastrowid



def normalize_branch(value):
    """Normalize branch/department values for case-insensitive comparisons."""
    return (value or "").strip().lower()


def normalize_year(value):
    """Normalize common year labels to 1st/2nd/3rd Year."""
    v = (value or "").strip().lower().replace("-", " ")
    if "1st" in v or re.search(r"\b1\s*st\b", v) or v in {"1", "first year"}:
        return "1st Year"
    if "2nd" in v or re.search(r"\b2\s*nd\b", v) or v in {"2", "second year"}:
        return "2nd Year"
    if "3rd" in v or re.search(r"\b3\s*rd\b", v) or v in {"3", "third year"}:
        return "3rd Year"
    if "all" in v:
        return "ALL"
    return value.strip() if value else ""


def ensure_access_schema():
    """Add only the branch/year access fields needed by EduNexa.

    This is a migration: existing rows are preserved. It does not recreate
    or seed the database.
    """
    db = get_db()
    tables = {r["name"] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}

    def add_column(table, column, definition):
        cols = {r["name"] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    if "students" in tables:
        add_column("students", "academic_year", "TEXT")
    if "subjects" in tables:
        add_column("subjects", "academic_year", "TEXT")
        add_column("subjects", "branch_scope", "TEXT")
    if "notifications" in tables:
        add_column("notifications", "target_branch", "TEXT")
        add_column("notifications", "target_year", "TEXT")

    db.execute("""
        CREATE TABLE IF NOT EXISTS faculty_scopes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            faculty_id INTEGER NOT NULL,
            branch_scope TEXT NOT NULL,
            academic_year TEXT NOT NULL,
            UNIQUE(faculty_id, branch_scope, academic_year),
            FOREIGN KEY(faculty_id) REFERENCES faculty(id) ON DELETE CASCADE
        )
    """)

    # Preserve current data while adding the new fields.
    if "students" in tables:
        rows = db.execute("SELECT id, class_name, academic_year FROM students").fetchall()
        for r in rows:
            if not r["academic_year"]:
                y = normalize_year(r["class_name"])
                if y:
                    db.execute("UPDATE students SET academic_year=? WHERE id=?", (y, r["id"]))

    if "subjects" in tables:
        # Existing CME subjects from the current project.
        db.execute("""
            UPDATE subjects SET academic_year='1st Year', branch_scope='CME'
            WHERE lower(name)='c programming' AND lower(COALESCE(department,''))='cme'
              AND (academic_year IS NULL OR academic_year='')
        """)
        db.execute("""
            UPDATE subjects SET academic_year='2nd Year', branch_scope='CME'
            WHERE lower(name)='web technologies' AND lower(COALESCE(department,''))='cme'
              AND (academic_year IS NULL OR academic_year='')
        """)
        db.execute("""
            UPDATE subjects SET academic_year='3rd Year', branch_scope='CME'
            WHERE lower(name)='python' AND lower(COALESCE(department,''))='cme'
              AND (academic_year IS NULL OR academic_year='')
        """)
        # Legacy Computer Science demo data is tied to the existing 3rd-year
        # Computer Science students, so preserve access by assigning that year.
        db.execute("""
            UPDATE subjects SET academic_year='3rd Year', branch_scope=COALESCE(NULLIF(branch_scope,''), department)
            WHERE lower(COALESCE(department,''))='computer science'
              AND (academic_year IS NULL OR academic_year='')
        """)
        db.execute("""
            UPDATE subjects SET branch_scope=COALESCE(NULLIF(branch_scope,''), department)
            WHERE branch_scope IS NULL OR branch_scope=''
        """)

    # Create initial faculty scopes from each faculty's existing assigned subjects.
    if "faculty_subjects" in tables and "subjects" in tables:
        rows = db.execute("""
            SELECT DISTINCT fs.faculty_id, COALESCE(s.branch_scope, s.department) AS branch_scope,
                   COALESCE(s.academic_year, 'ALL') AS academic_year
            FROM faculty_subjects fs
            JOIN subjects s ON s.id=fs.subject_id
        """).fetchall()
        for r in rows:
            branch = r["branch_scope"] or "ALL"
            year = r["academic_year"] or "ALL"
            db.execute("""
                INSERT OR IGNORE INTO faculty_scopes(faculty_id, branch_scope, academic_year)
                VALUES (?,?,?)
            """, (r["faculty_id"], branch, year))

    db.commit()


@app.before_request
def _ensure_access_schema():
    # Migrate the existing database in place; never call seed.py or recreate it.
    if os.path.exists(DB_PATH):
        ensure_access_schema()


def current_student():
    sid = current_student_id()
    return query_db("SELECT * FROM students WHERE id=?", (sid,), one=True)


def student_year(student):
    return normalize_year(student["academic_year"] or student["class_name"])


def student_subject_clause(student, alias="subjects"):
    branch = normalize_branch(student["department"])
    year = student_year(student)
    return f"""(
        lower(COALESCE({alias}.branch_scope, {alias}.department, ''))='all'
        OR lower(COALESCE({alias}.branch_scope, {alias}.department, ''))=?
    ) AND (
        COALESCE({alias}.academic_year, 'ALL')='ALL'
        OR COALESCE({alias}.academic_year, 'ALL')=?
    )""", (branch, year)


def faculty_scope_clause(fid, student_alias="students"):
    return f"""EXISTS (
        SELECT 1 FROM faculty_scopes fsc
        WHERE fsc.faculty_id=?
          AND (lower(fsc.branch_scope)='all' OR lower(fsc.branch_scope)=lower(COALESCE({student_alias}.department,'')))
          AND (upper(fsc.academic_year)='ALL' OR fsc.academic_year=COALESCE({student_alias}.academic_year,''))
    )""", (fid,)


def faculty_can_manage_student(fid, student_id, subject_id):
    row = query_db("""
        SELECT 1
        FROM students st
        JOIN faculty_scopes fs ON fs.faculty_id=?
        JOIN faculty_subjects fsub ON fsub.faculty_id=fs.faculty_id AND fsub.subject_id=?
        JOIN subjects su ON su.id=fsub.subject_id
        WHERE st.id=?
          AND (lower(fs.branch_scope)='all' OR lower(fs.branch_scope)=lower(COALESCE(st.department,'')))
          AND (upper(fs.academic_year)='ALL' OR fs.academic_year=COALESCE(st.academic_year,''))
          AND (lower(COALESCE(su.branch_scope,su.department,''))='all'
               OR lower(COALESCE(su.branch_scope,su.department,''))=lower(COALESCE(st.department,'')))
          AND (COALESCE(su.academic_year,'ALL')='ALL'
               OR COALESCE(su.academic_year,'ALL')=COALESCE(st.academic_year,''))
        LIMIT 1
    """, (fid, subject_id, student_id), one=True)
    return bool(row)


def faculty_subjects_for(fid):
    return query_db("""
        SELECT DISTINCT subjects.*
        FROM subjects
        JOIN faculty_subjects ON faculty_subjects.subject_id=subjects.id
        WHERE faculty_subjects.faculty_id=?
        ORDER BY subjects.name
    """, (fid,))


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# ---------------------------------------------------------------------------
# Quiz proctoring helpers
# ---------------------------------------------------------------------------
def ensure_proctoring_table():
    """Create the per-attempt proctoring event table if it does not exist."""
    exec_db(
        """
        CREATE TABLE IF NOT EXISTS quiz_violations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL,
            violation_type TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            FOREIGN KEY (attempt_id) REFERENCES quiz_attempts(id) ON DELETE CASCADE
        )
        """
    )


def get_violation_count(attempt_id):
    ensure_proctoring_table()
    row = query_db(
        "SELECT COUNT(*) AS c FROM quiz_violations WHERE attempt_id=?",
        (attempt_id,), one=True
    )
    return int(row["c"] or 0)


# ---------------------------------------------------------------------------
# Quiz / online exam helpers
# ---------------------------------------------------------------------------
def parse_dt(value):
    """Parses an ISO-ish datetime string (from <input type=datetime-local>
    or stored in the DB) into a datetime object."""
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M")


def now_str():
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


def fmt_dt(value):
    """Friendly display format for a stored ISO datetime string."""
    try:
        return parse_dt(value).strftime("%d %b %Y, %I:%M %p")
    except Exception:
        return value


app.jinja_env.filters["fmt_dt"] = fmt_dt


def quiz_seconds_remaining(quiz, attempt=None):
    """Seconds left for a student to finish this quiz: bounded by both the
    quiz's own duration (counted from when they started) and the hard
    quiz end_time deadline."""
    end_dt = parse_dt(quiz["end_time"])
    now_dt = datetime.now()
    time_left_to_deadline = (end_dt - now_dt).total_seconds()

    if attempt is not None and attempt["started_at"]:
        started_dt = parse_dt(attempt["started_at"].replace(" ", "T")[:16]) \
            if isinstance(attempt["started_at"], str) else attempt["started_at"]
        duration_end = started_dt + timedelta(minutes=quiz["duration_minutes"])
        time_left_to_duration = (duration_end - now_dt).total_seconds()
        return max(0, int(min(time_left_to_deadline, time_left_to_duration)))

    return max(0, int(min(time_left_to_deadline, quiz["duration_minutes"] * 60)))


def finalize_if_expired(quiz, attempt):
    """If an in-progress attempt has run out of time (either its own
    duration or the quiz's hard deadline), auto-submit it with whatever
    was recorded (nothing, in our no-autosave design) and mark it expired."""
    if attempt["status"] != "in_progress":
        return attempt
    if quiz_seconds_remaining(quiz, attempt) > 0:
        return attempt

    total_marks = query_db(
        "SELECT COALESCE(SUM(marks),0) t FROM quiz_questions WHERE quiz_id = ?",
        (quiz["id"],), one=True
    )["t"]
    exec_db(
        "UPDATE quiz_attempts SET status='expired', submitted_at=?, score=0, total_marks=? WHERE id=?",
        (datetime.now().isoformat(timespec="minutes"), total_marks, attempt["id"])
    )
    return query_db("SELECT * FROM quiz_attempts WHERE id=?", (attempt["id"],), one=True)


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
def login_required(role=None):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login"))
            if role and session.get("role") != role:
                flash("You don't have access to that page.", "danger")
                return redirect(url_for("dashboard_redirect"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def current_user():
    if "user_id" not in session:
        return None
    return query_db("SELECT * FROM users WHERE id = ?", (session["user_id"],), one=True)


def current_student_id():
    """Returns the students.id row for the logged-in student user."""
    row = query_db("SELECT id FROM students WHERE user_id = ?", (session["user_id"],), one=True)
    return row["id"] if row else None


def current_faculty_id():
    row = query_db("SELECT id FROM faculty WHERE user_id = ?", (session["user_id"],), one=True)
    return row["id"] if row else None


@app.context_processor
def inject_globals():
    return {
        "current_user": current_user(),
        "now": datetime.now(),
    }


# ---------------------------------------------------------------------------
# Public routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard_redirect"))
    return render_template("index.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = query_db("SELECT * FROM users WHERE username = ?", (username,), one=True)
        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["role"] = user["role"]
            session["name"] = user["name"]
            flash(f"Welcome back, {user['name']}!", "success")
            return redirect(url_for("dashboard_redirect"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required()
def dashboard_redirect():
    role = session.get("role")
    if role == "student":
        return redirect(url_for("student_dashboard"))
    if role == "faculty":
        return redirect(url_for("faculty_dashboard"))
    if role == "admin":
        return redirect(url_for("admin_dashboard"))
    return redirect(url_for("login"))


# ===========================================================================
# STUDENT ROUTES
# ===========================================================================
@app.route("/student/dashboard")
@login_required("student")
def student_dashboard():
    sid = current_student_id()
    student = current_student()
    clause, cargs = student_subject_clause(student)
    marks_avg = query_db(
        f"""SELECT AVG(marks_obtained * 100.0 / max_marks) as avg_pct
            FROM marks JOIN subjects ON subjects.id=marks.subject_id
            WHERE marks.student_id = ? AND {clause}""",
        (sid,) + cargs, one=True
    )["avg_pct"] or 0
    total_att = query_db(
        f"""SELECT COUNT(*) c FROM attendance JOIN subjects ON subjects.id=attendance.subject_id
            WHERE attendance.student_id = ? AND {clause}""", (sid,) + cargs, one=True
    )["c"]
    present_att = query_db(
        f"""SELECT COUNT(*) c FROM attendance JOIN subjects ON subjects.id=attendance.subject_id
            WHERE attendance.student_id = ? AND status='Present' AND {clause}""", (sid,) + cargs, one=True
    )["c"]
    att_pct = (present_att / total_att * 100) if total_att else 0
    upcoming_exams = query_db(
        f"""SELECT exams.*, subjects.name as subject_name FROM exams
            JOIN subjects ON subjects.id = exams.subject_id
            WHERE exam_date >= ? AND {clause}
            ORDER BY exam_date ASC LIMIT 5""",
        (date.today().isoformat(),) + cargs
    )
    pending_tasks = query_db(
        "SELECT COUNT(*) c FROM planner_tasks WHERE student_id = ? AND completed = 0", (sid,), one=True
    )["c"]
    recent_notifications = query_db(
        """SELECT * FROM notifications
           WHERE target_role='all'
              OR (target_role='student' AND
                  (target_branch IS NULL OR lower(target_branch)='all' OR lower(target_branch)=lower(?))
                  AND (target_year IS NULL OR upper(target_year)='ALL' OR target_year=?))
           ORDER BY created_at DESC LIMIT 5""",
        (student["department"], student_year(student))
    )
    return render_template(
        "student/dashboard.html", student=student, marks_avg=round(marks_avg, 1),
        att_pct=round(att_pct, 1), upcoming_exams=upcoming_exams,
        pending_tasks=pending_tasks, recent_notifications=recent_notifications
    )

@app.route("/student/chatbot", methods=["GET"])
@login_required("student")
def student_chatbot():
    sid = current_student_id()
    history = query_db(
        "SELECT * FROM chat_history WHERE student_id = ? ORDER BY timestamp ASC LIMIT 50", (sid,)
    )
    return render_template("student/chatbot.html", history=history)


def generate_bot_response(sid, message):
    msg = message.lower()
    student = current_student()
    clause, cargs = student_subject_clause(student)

    if any(k in msg for k in ["marks", "grade", "score"]):
        rows = query_db(
            f"""SELECT subjects.name, AVG(marks_obtained*100.0/max_marks) as pct
                FROM marks JOIN subjects ON subjects.id = marks.subject_id
                WHERE student_id = ? AND {clause}
                GROUP BY subjects.name""", (sid,) + cargs
        )
        if not rows:
            return "I couldn't find any marks on record for you yet."
        return "Here's your average performance by subject — " + "; ".join(
            f"{r['name']}: {round(r['pct'],1)}%" for r in rows
        ) + "."

    if any(k in msg for k in ["attendance"]):
        total = query_db(
            f"""SELECT COUNT(*) c FROM attendance JOIN subjects ON subjects.id=attendance.subject_id
                WHERE attendance.student_id=? AND {clause}""", (sid,) + cargs, one=True
        )["c"]
        present = query_db(
            f"""SELECT COUNT(*) c FROM attendance JOIN subjects ON subjects.id=attendance.subject_id
                WHERE attendance.student_id=? AND status='Present' AND {clause}""", (sid,) + cargs, one=True
        )["c"]
        pct = round((present/total*100), 1) if total else 0
        return f"Your overall attendance is {pct}% ({present} of {total} recorded classes)."

    if "quiz" in msg:
        now = now_str()
        live = query_db(
            f"""SELECT quizzes.*, subjects.name as subj FROM quizzes
                JOIN subjects ON subjects.id = quizzes.subject_id
                WHERE start_time <= ? AND end_time >= ? AND {clause}
                  AND quizzes.id NOT IN (SELECT quiz_id FROM quiz_attempts WHERE student_id = ?)
                ORDER BY end_time ASC""", (now, now) + cargs + (sid,)
        )
        if live:
            return "You have a live quiz available right now! " + "; ".join(
                f"{q['title']} ({q['subj']}) — open until {fmt_dt(q['end_time'])}" for q in live
            ) + ". Head to the Online Exam tab to attempt it."
        upcoming = query_db(
            f"""SELECT quizzes.*, subjects.name as subj FROM quizzes
                JOIN subjects ON subjects.id = quizzes.subject_id
                WHERE start_time > ? AND {clause}
                ORDER BY start_time ASC LIMIT 3""", (now,) + cargs
        )
        if upcoming:
            return "No quiz is live right now, but coming up: " + "; ".join(
                f"{q['title']} ({q['subj']}) opens {fmt_dt(q['start_time'])}" for q in upcoming
            ) + "."
        return "There's no quiz available or scheduled for you right now. Check back later!"

    if any(k in msg for k in ["exam", "test"]):
        rows = query_db(
            f"""SELECT exams.title, exams.exam_date, subjects.name as subj
                FROM exams JOIN subjects ON subjects.id = exams.subject_id
                WHERE exam_date >= ? AND {clause}
                ORDER BY exam_date ASC LIMIT 3""", (date.today().isoformat(),) + cargs
        )
        if not rows:
            return "There are no upcoming exams scheduled at the moment."
        return "Upcoming exams: " + "; ".join(
            f"{r['title']} ({r['subj']}) on {r['exam_date']}" for r in rows
        ) + "."

    if any(k in msg for k in ["task", "planner", "todo", "to-do"]):
        pending = query_db(
            "SELECT COUNT(*) c FROM planner_tasks WHERE student_id=? AND completed=0", (sid,), one=True
        )["c"]
        return f"You have {pending} pending task(s) in your planner. Check the Planner tab to review them."
    if any(k in msg for k in ["hi", "hello", "hey"]):
        return "Hello! I'm your EduNexa study assistant. Ask me about your marks, attendance, exams, or tasks."
    if any(k in msg for k in ["note", "material", "pdf"]):
        return "You can find subject notes uploaded by your faculty under the Notes section."
    if any(k in msg for k in ["thank", "thanks"]):
        return "You're welcome! Let me know if there's anything else you need."
    return ("I'm a simple assistant for now — I can help with your marks, attendance, "
            "upcoming exams, or planner tasks. Try asking something like 'What's my attendance?'")

@app.route("/student/chatbot/ask", methods=["POST"])
@login_required("student")
def student_chatbot_ask():
    sid = current_student_id()
    message = request.form.get("message", "").strip()
    if not message:
        return jsonify({"error": "empty message"}), 400
    response = generate_bot_response(sid, message)
    exec_db(
        "INSERT INTO chat_history (student_id, message, response) VALUES (?,?,?)",
        (sid, message, response)
    )
    return jsonify({"response": response})


@app.route("/student/planner", methods=["GET", "POST"])
@login_required("student")
def student_planner():
    sid = current_student_id()
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        due_date = request.form.get("due_date", "").strip()
        if title:
            exec_db(
                "INSERT INTO planner_tasks (student_id, title, description, due_date) VALUES (?,?,?,?)",
                (sid, title, description, due_date)
            )
            flash("Task added to your planner.", "success")
        return redirect(url_for("student_planner"))

    tasks = query_db(
        "SELECT * FROM planner_tasks WHERE student_id = ? ORDER BY completed ASC, due_date ASC", (sid,)
    )
    return render_template("student/planner.html", tasks=tasks)


@app.route("/student/planner/toggle/<int:task_id>")
@login_required("student")
def student_planner_toggle(task_id):
    sid = current_student_id()
    task = query_db("SELECT * FROM planner_tasks WHERE id=? AND student_id=?", (task_id, sid), one=True)
    if task:
        exec_db("UPDATE planner_tasks SET completed = ? WHERE id = ?", (0 if task["completed"] else 1, task_id))
    return redirect(url_for("student_planner"))


@app.route("/student/planner/delete/<int:task_id>")
@login_required("student")
def student_planner_delete(task_id):
    sid = current_student_id()
    exec_db("DELETE FROM planner_tasks WHERE id=? AND student_id=?", (task_id, sid))
    flash("Task removed.", "info")
    return redirect(url_for("student_planner"))


@app.route("/student/notes")
@login_required("student")
def student_notes():
    student = current_student()
    subject_filter = request.args.get("subject", "")
    clause, args = student_subject_clause(student)
    subjects = query_db(f"SELECT * FROM subjects WHERE {clause} ORDER BY name", args)
    if subject_filter:
        notes = query_db(
            f"""SELECT notes.*, subjects.name as subject_name, users.name as faculty_name
                FROM notes JOIN subjects ON subjects.id = notes.subject_id
                JOIN faculty ON faculty.id = notes.faculty_id
                JOIN users ON users.id = faculty.user_id
                WHERE notes.subject_id = ? AND {clause} ORDER BY upload_date DESC""",
            (subject_filter,) + args
        )
    else:
        notes = query_db(
            f"""SELECT notes.*, subjects.name as subject_name, users.name as faculty_name
                FROM notes JOIN subjects ON subjects.id = notes.subject_id
                JOIN faculty ON faculty.id = notes.faculty_id
                JOIN users ON users.id = faculty.user_id
                WHERE {clause} ORDER BY upload_date DESC""", args
        )
    return render_template("student/notes.html", notes=notes, subjects=subjects, subject_filter=subject_filter)

@app.route("/uploads/notes/<path:filename>")
@login_required()
def download_note(filename):
    if session.get("role") == "student":
        student = current_student()
        clause, args = student_subject_clause(student)
        note = query_db(
            f"""SELECT notes.id FROM notes
                JOIN subjects ON subjects.id=notes.subject_id
                WHERE notes.filename=? AND {clause}""", (filename,) + args, one=True
        )
        if not note:
            abort(403)
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename, as_attachment=True)

@app.route("/student/exams")
@login_required("student")
def student_exams():
    student = current_student()
    clause, args = student_subject_clause(student)
    exams = query_db(
        f"""SELECT exams.*, subjects.name as subject_name, users.name as faculty_name
            FROM exams JOIN subjects ON subjects.id = exams.subject_id
            JOIN faculty ON faculty.id = exams.faculty_id
            JOIN users ON users.id = faculty.user_id
            WHERE {clause} ORDER BY exam_date ASC""", args
    )
    return render_template("student/exams.html", exams=exams, today=date.today().isoformat())

@app.route("/student/marks")
@login_required("student")
def student_marks():
    sid = current_student_id()
    student = current_student()
    clause, args = student_subject_clause(student)
    marks = query_db(
        f"""SELECT marks.*, subjects.name as subject_name FROM marks
            JOIN subjects ON subjects.id = marks.subject_id
            WHERE student_id = ? AND {clause}
            ORDER BY subjects.name, exam_type""", (sid,) + args
    )
    chart_labels = [f"{m['subject_name']} ({m['exam_type']})" for m in marks]
    chart_values = [round(m["marks_obtained"] * 100.0 / m["max_marks"], 1) for m in marks]
    return render_template("student/marks.html", marks=marks, chart_labels=chart_labels, chart_values=chart_values)

@app.route("/student/attendance")
@login_required("student")
def student_attendance():
    sid = current_student_id()
    student = current_student()
    clause, args = student_subject_clause(student)
    subjects = query_db(
        f"""SELECT subjects.id, subjects.name,
                  COUNT(attendance.id) as total,
                  SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) as present
           FROM subjects LEFT JOIN attendance
             ON attendance.subject_id = subjects.id AND attendance.student_id = ?
           WHERE {clause}
           GROUP BY subjects.id ORDER BY subjects.name""", (sid,) + args
    )
    records = query_db(
        f"""SELECT attendance.*, subjects.name as subject_name FROM attendance
            JOIN subjects ON subjects.id = attendance.subject_id
            WHERE student_id = ? AND {clause}
            ORDER BY date DESC LIMIT 30""", (sid,) + args
    )
    return render_template("student/attendance.html", subjects=subjects, records=records)

@app.route("/student/performance")
@login_required("student")
def student_performance():
    sid = current_student_id()
    student = current_student()
    clause, args = student_subject_clause(student)
    subject_perf = query_db(
        f"""SELECT subjects.name,
                  AVG(marks.marks_obtained*100.0/marks.max_marks) as marks_pct
           FROM subjects LEFT JOIN marks
             ON marks.subject_id = subjects.id AND marks.student_id = ?
           WHERE {clause}
           GROUP BY subjects.id ORDER BY subjects.name""", (sid,) + args
    )
    att_by_subject = query_db(
        f"""SELECT subjects.name,
                  COUNT(attendance.id) as total,
                  SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) as present
           FROM subjects LEFT JOIN attendance
             ON attendance.subject_id = subjects.id AND attendance.student_id = ?
           WHERE {clause}
           GROUP BY subjects.id ORDER BY subjects.name""", (sid,) + args
    )
    labels = [r["name"] for r in subject_perf]
    marks_data = [round(r["marks_pct"] or 0, 1) for r in subject_perf]
    att_data = [round((r["present"] / r["total"] * 100), 1) if r["total"] else 0 for r in att_by_subject]
    return render_template("student/performance.html", labels=labels, marks_data=marks_data, att_data=att_data)

@app.route("/student/notifications")
@login_required("student")
def student_notifications():
    student = current_student()
    notifications = query_db(
        """SELECT * FROM notifications
           WHERE target_role='all'
              OR (target_role='student' AND
                  (target_branch IS NULL OR lower(target_branch)='all' OR lower(target_branch)=lower(?))
                  AND (target_year IS NULL OR upper(target_year)='ALL' OR target_year=?))
           ORDER BY created_at DESC""",
        (student["department"], student_year(student))
    )
    return render_template("student/notifications.html", notifications=notifications)

@app.route("/student/quizzes")
@login_required("student")
def student_quizzes():
    sid = current_student_id()
    student = current_student()
    clause, args = student_subject_clause(student)
    now = now_str()
    all_quizzes = query_db(
        f"""SELECT quizzes.*, subjects.name as subject_name, users.name as faculty_name
            FROM quizzes
            JOIN subjects ON subjects.id = quizzes.subject_id
            JOIN faculty ON faculty.id = quizzes.faculty_id
            JOIN users ON users.id = faculty.user_id
            WHERE {clause}
            ORDER BY start_time DESC""", args
    )
    live, upcoming, completed = [], [], []
    for q in all_quizzes:
        attempt = query_db(
            "SELECT * FROM quiz_attempts WHERE quiz_id=? AND student_id=?", (q["id"], sid), one=True
        )
        if attempt:
            attempt = finalize_if_expired(q, attempt)
        if attempt and attempt["status"] in ("submitted", "expired"):
            completed.append({"quiz": q, "attempt": attempt})
        elif q["end_time"] < now:
            completed.append({"quiz": q, "attempt": None})
        elif q["start_time"] <= now <= q["end_time"]:
            live.append({"quiz": q, "attempt": attempt})
        else:
            upcoming.append({"quiz": q, "attempt": None})
    return render_template("student/quizzes.html", live=live, upcoming=upcoming, completed=completed)

@app.route("/student/quizzes/<int:quiz_id>/start", methods=["POST"])
@login_required("student")
def student_quiz_start(quiz_id):
    sid = current_student_id()
    quiz = query_db("SELECT * FROM quizzes WHERE id=?", (quiz_id,), one=True)
    if not quiz:
        abort(404)
    student = current_student()
    clause, args = student_subject_clause(student)
    allowed = query_db(
        f"SELECT quizzes.id FROM quizzes JOIN subjects ON subjects.id=quizzes.subject_id WHERE quizzes.id=? AND {clause}",
        (quiz_id,) + args, one=True
    )
    if not allowed:
        abort(403)

    now = now_str()
    if not (quiz["start_time"] <= now <= quiz["end_time"]):
        flash("This quiz isn't currently open for attempts.", "warning")
        return redirect(url_for("student_quizzes"))

    existing = query_db(
        "SELECT * FROM quiz_attempts WHERE quiz_id=? AND student_id=?", (quiz_id, sid), one=True
    )
    if not existing:
        exec_db(
            """INSERT INTO quiz_attempts (quiz_id, student_id, started_at, status)
               VALUES (?,?,?, 'in_progress')""",
            (quiz_id, sid, datetime.now().isoformat(timespec="minutes"))
        )
    return redirect(url_for("student_quiz_attempt", quiz_id=quiz_id))


@app.route("/student/quizzes/<int:quiz_id>/violation", methods=["POST"])
@login_required("student")
def student_quiz_violation(quiz_id):
    """Record a client-side proctoring event.

    The first violation is recorded and allowed to continue. Once the
    violation count becomes greater than 1, the client is instructed to
    auto-submit the quiz.
    """
    sid = current_student_id()
    quiz = query_db("SELECT * FROM quizzes WHERE id=?", (quiz_id,), one=True)
    attempt = query_db(
        "SELECT * FROM quiz_attempts WHERE quiz_id=? AND student_id=?",
        (quiz_id, sid), one=True
    )

    if not quiz or not attempt:
        return jsonify({"error": "quiz/attempt not found"}), 404

    if attempt["status"] != "in_progress":
        return jsonify({
            "violation_count": get_violation_count(attempt["id"]),
            "auto_submit": True
        })

    violation_type = request.json.get("type", "unknown") if request.is_json else request.form.get("type", "unknown")
    allowed_types = {"tab_switch", "copy", "paste", "cut", "window_blur"}
    if violation_type not in allowed_types:
        violation_type = "unknown"

    ensure_proctoring_table()
    exec_db(
        """INSERT INTO quiz_violations (attempt_id, violation_type, occurred_at)
           VALUES (?,?,?)""",
        (attempt["id"], violation_type, datetime.now().isoformat(timespec="seconds"))
    )

    count = get_violation_count(attempt["id"])
    return jsonify({
        "violation_count": count,
        "auto_submit": count > 1
    })


@app.route("/student/quizzes/<int:quiz_id>/attempt")
@login_required("student")
def student_quiz_attempt(quiz_id):
    sid = current_student_id()
    quiz = query_db("SELECT * FROM quizzes WHERE id=?", (quiz_id,), one=True)
    if not quiz:
        abort(404)

    attempt = query_db(
        "SELECT * FROM quiz_attempts WHERE quiz_id=? AND student_id=?", (quiz_id, sid), one=True
    )
    if not attempt:
        flash("Please start the quiz from the Online Exam page first.", "warning")
        return redirect(url_for("student_quizzes"))

    attempt = finalize_if_expired(quiz, attempt)
    if attempt["status"] != "in_progress":
        return redirect(url_for("student_quiz_result", quiz_id=quiz_id))

    questions = query_db("SELECT * FROM quiz_questions WHERE quiz_id=?", (quiz_id,))
    seconds_left = quiz_seconds_remaining(quiz, attempt)

    violation_count = get_violation_count(attempt["id"])

    return render_template(
        "student/quiz_attempt.html", quiz=quiz, questions=questions,
        seconds_left=seconds_left, violation_count=violation_count
    )


@app.route("/student/quizzes/<int:quiz_id>/submit", methods=["POST"])
@login_required("student")
def student_quiz_submit(quiz_id):
    ensure_proctoring_table()
    sid = current_student_id()
    quiz = query_db("SELECT * FROM quizzes WHERE id=?", (quiz_id,), one=True)
    attempt = query_db(
        "SELECT * FROM quiz_attempts WHERE quiz_id=? AND student_id=?", (quiz_id, sid), one=True
    )
    if not quiz or not attempt:
        abort(404)

    if attempt["status"] != "in_progress":
        return redirect(url_for("student_quiz_result", quiz_id=quiz_id))

    questions = query_db("SELECT * FROM quiz_questions WHERE quiz_id=?", (quiz_id,))
    score = 0.0
    total_marks = 0.0
    for q in questions:
        total_marks += q["marks"]
        selected = request.form.get(f"question_{q['id']}")
        is_correct = 1 if selected == q["correct_option"] else 0
        if is_correct:
            score += q["marks"]
        exec_db(
            """INSERT INTO quiz_answers (attempt_id, question_id, selected_option, is_correct)
               VALUES (?,?,?,?)""",
            (attempt["id"], q["id"], selected, is_correct)
        )

    exec_db(
        """UPDATE quiz_attempts SET status='submitted', submitted_at=?, score=?, total_marks=?
           WHERE id=?""",
        (datetime.now().isoformat(timespec="minutes"), score, total_marks, attempt["id"])
    )
    flash("Quiz submitted! Here's how you did.", "success")
    return redirect(url_for("student_quiz_result", quiz_id=quiz_id))


@app.route("/student/quizzes/<int:quiz_id>/result")
@login_required("student")
def student_quiz_result(quiz_id):
    sid = current_student_id()
    quiz = query_db(
        """SELECT quizzes.*, subjects.name as subject_name FROM quizzes
           JOIN subjects ON subjects.id = quizzes.subject_id WHERE quizzes.id=?""", (quiz_id,), one=True
    )
    attempt = query_db(
        "SELECT * FROM quiz_attempts WHERE quiz_id=? AND student_id=?", (quiz_id, sid), one=True
    )
    if not quiz or not attempt or attempt["status"] == "in_progress":
        flash("You haven't completed this quiz yet.", "warning")
        return redirect(url_for("student_quizzes"))

    breakdown = query_db(
        """SELECT quiz_answers.*, quiz_questions.question_text, quiz_questions.option_a,
                  quiz_questions.option_b, quiz_questions.option_c, quiz_questions.option_d,
                  quiz_questions.correct_option, quiz_questions.marks
           FROM quiz_questions
           LEFT JOIN quiz_answers ON quiz_answers.question_id = quiz_questions.id
                                  AND quiz_answers.attempt_id = ?
           WHERE quiz_questions.quiz_id = ?""",
        (attempt["id"], quiz_id)
    )
    pct = round((attempt["score"] / attempt["total_marks"] * 100), 1) if attempt["total_marks"] else 0
    violation_count = get_violation_count(attempt["id"])

    return render_template(
        "student/quiz_result.html", quiz=quiz, attempt=attempt,
        breakdown=breakdown, pct=pct, violation_count=violation_count
    )


# ===========================================================================
# FACULTY ROUTES
# ===========================================================================
@app.route("/faculty/dashboard")
@login_required("faculty")
def faculty_dashboard():
    fid = current_faculty_id()

    my_subjects = faculty_subjects_for(fid)

    scope_clause, scope_args = faculty_scope_clause(fid)

    total_students = query_db(
        f"""SELECT COUNT(*) c FROM students WHERE {scope_clause}""",
        scope_args,
        one=True
    )["c"]

    upcoming_exams = query_db(
        """SELECT exams.*, subjects.name as subject_name
           FROM exams
           JOIN subjects ON subjects.id = exams.subject_id
           WHERE faculty_id = ?
             AND exam_date >= ?
           ORDER BY exam_date ASC""",
        (fid, date.today().isoformat())
    )

    notes_count = query_db(
        "SELECT COUNT(*) c FROM notes WHERE faculty_id = ?",
        (fid,),
        one=True
    )["c"]

    active_quizzes = query_db(
        "SELECT COUNT(*) c FROM quizzes WHERE faculty_id=? AND end_time >= ?",
        (fid, now_str()),
        one=True
    )["c"]

    recent_quiz_results = query_db(
        """SELECT quiz_attempts.*,
                  quizzes.title as quiz_title,
                  users.name as student_name
           FROM quiz_attempts
           JOIN quizzes
                ON quizzes.id = quiz_attempts.quiz_id
           JOIN students
                ON students.id = quiz_attempts.student_id
           JOIN users
                ON users.id = students.user_id
           WHERE quizzes.faculty_id = ?
             AND quiz_attempts.status IN ('submitted','expired')
             AND EXISTS (
                 SELECT 1
                 FROM faculty_scopes fs
                 JOIN subjects su
                      ON su.id = quizzes.subject_id
                 WHERE fs.faculty_id = ?
                   AND (
                       lower(fs.branch_scope)='all'
                       OR lower(fs.branch_scope)=
                          lower(COALESCE(students.department,''))
                   )
                   AND (
                       upper(fs.academic_year)='ALL'
                       OR fs.academic_year=
                          COALESCE(students.academic_year,'')
                   )
                   AND (
                       lower(COALESCE(su.branch_scope,su.department,''))
                       ='all'
                       OR lower(COALESCE(su.branch_scope,su.department,''))
                          = lower(COALESCE(students.department,''))
                   )
                   AND (
                       COALESCE(su.academic_year,'ALL')='ALL'
                       OR COALESCE(su.academic_year,'ALL')
                          = COALESCE(students.academic_year,'')
                   )
             )
           ORDER BY quiz_attempts.submitted_at DESC
           LIMIT 8""",
        (fid, fid)
    )

    # ---------------------------------------------------------
    # ADMIN NOTIFICATIONS FOR FACULTY
    # ---------------------------------------------------------
    recent_notifications = query_db(
        """SELECT *
           FROM notifications
           WHERE target_role='all'
              OR target_role='faculty'
           ORDER BY created_at DESC
           LIMIT 5"""
    )

    return render_template(
        "faculty/dashboard.html",
        my_subjects=my_subjects,
        total_students=total_students,
        upcoming_exams=upcoming_exams,
        notes_count=notes_count,
        active_quizzes=active_quizzes,
        recent_quiz_results=recent_quiz_results,
        recent_notifications=recent_notifications
    )
@app.route("/faculty/students")
@login_required("faculty")
def faculty_students():
    fid = current_faculty_id()
    search = request.args.get("q", "").strip()
    params = [fid]
    search_sql = ""
    if search:
        like = f"%{search}%"
        search_sql = "AND (users.name LIKE ? OR students.roll_no LIKE ?)"
        params += [like, like]
    students = query_db(
        f"""SELECT students.*, users.name, users.email
            FROM students JOIN users ON users.id = students.user_id
            WHERE EXISTS (
                SELECT 1 FROM faculty_scopes fs
                WHERE fs.faculty_id=?
                  AND (lower(fs.branch_scope)='all' OR lower(fs.branch_scope)=lower(COALESCE(students.department,'')))
                  AND (upper(fs.academic_year)='ALL' OR fs.academic_year=COALESCE(students.academic_year,''))
            ) {search_sql}
            ORDER BY CASE WHEN students.academic_year='1st Year' THEN 1
                          WHEN students.academic_year='2nd Year' THEN 2
                          WHEN students.academic_year='3rd Year' THEN 3 ELSE 4 END,
                     lower(students.department), users.name""", params
    )
    groups = {}
    for s in students:
        key = (s["academic_year"] or normalize_year(s["class_name"]) or "Unknown Year",
               s["department"] or "Unknown Branch")
        groups.setdefault(key, []).append(s)
    return render_template("faculty/students.html", students=students, groups=groups, search=search)

@app.route("/faculty/marks", methods=["GET", "POST"])
@login_required("faculty")
def faculty_marks():
    fid = current_faculty_id()
    my_subjects = faculty_subjects_for(fid)
    students = query_db(
        """SELECT students.*, users.name FROM students
           JOIN users ON users.id = students.user_id
           WHERE EXISTS (
               SELECT 1 FROM faculty_scopes fs
               WHERE fs.faculty_id=?
                 AND (lower(fs.branch_scope)='all' OR lower(fs.branch_scope)=lower(COALESCE(students.department,'')))
                 AND (upper(fs.academic_year)='ALL' OR fs.academic_year=COALESCE(students.academic_year,''))
           )
           ORDER BY CASE WHEN students.academic_year='1st Year' THEN 1
                         WHEN students.academic_year='2nd Year' THEN 2
                         WHEN students.academic_year='3rd Year' THEN 3 ELSE 4 END,
                    lower(students.department), users.name""", (fid,)
    )
    if request.method == "POST":
        student_id = request.form.get("student_id")
        subject_id = request.form.get("subject_id")
        exam_type = request.form.get("exam_type", "").strip()
        marks_obtained = request.form.get("marks_obtained")
        max_marks = request.form.get("max_marks", "100")
        if student_id and subject_id and exam_type and marks_obtained:
            if not faculty_can_manage_student(fid, student_id, subject_id):
                flash("You are not assigned to this student's branch, year, and subject.", "danger")
            else:
                exec_db(
                    """INSERT INTO marks (student_id, subject_id, exam_type, marks_obtained, max_marks)
                       VALUES (?,?,?,?,?)""",
                    (student_id, subject_id, exam_type, float(marks_obtained), float(max_marks))
                )
                flash("Marks recorded successfully.", "success")
        return redirect(url_for("faculty_marks"))
    recent_marks = query_db(
        """SELECT marks.*, users.name as student_name, subjects.name as subject_name
           FROM marks JOIN students ON students.id = marks.student_id
           JOIN users ON users.id = students.user_id
           JOIN subjects ON subjects.id = marks.subject_id
           WHERE marks.subject_id IN (
               SELECT subject_id FROM faculty_subjects WHERE faculty_id = ?
           )
             AND EXISTS (
                 SELECT 1 FROM faculty_scopes fs
                 WHERE fs.faculty_id=?
                   AND (lower(fs.branch_scope)='all' OR lower(fs.branch_scope)=lower(COALESCE(students.department,'')))
                   AND (upper(fs.academic_year)='ALL' OR fs.academic_year=COALESCE(students.academic_year,''))
             )
           ORDER BY marks.created_at DESC LIMIT 30""", (fid, fid)
    )
    return render_template("faculty/marks.html", my_subjects=my_subjects, students=students, recent_marks=recent_marks)

@app.route("/faculty/marks/delete/<int:mark_id>")
@login_required("faculty")
def faculty_marks_delete(mark_id):
    exec_db("DELETE FROM marks WHERE id = ?", (mark_id,))
    flash("Mark entry deleted.", "info")
    return redirect(url_for("faculty_marks"))


@app.route("/faculty/attendance", methods=["GET", "POST"])
@login_required("faculty")
def faculty_attendance():
    fid = current_faculty_id()
    my_subjects = faculty_subjects_for(fid)
    students = query_db(
        """SELECT students.*, users.name FROM students
           JOIN users ON users.id = students.user_id
           WHERE EXISTS (
               SELECT 1 FROM faculty_scopes fs
               WHERE fs.faculty_id=?
                 AND (lower(fs.branch_scope)='all' OR lower(fs.branch_scope)=lower(COALESCE(students.department,'')))
                 AND (upper(fs.academic_year)='ALL' OR fs.academic_year=COALESCE(students.academic_year,''))
           )
           ORDER BY CASE WHEN students.academic_year='1st Year' THEN 1
                         WHEN students.academic_year='2nd Year' THEN 2
                         WHEN students.academic_year='3rd Year' THEN 3 ELSE 4 END,
                    lower(students.department), users.name""", (fid,)
    )
    if request.method == "POST":
        subject_id = request.form.get("subject_id")
        att_date = request.form.get("date")
        count = 0
        for student in students:
            status = request.form.get(f"status_{student['id']}")
            if status in ("Present", "Absent") and faculty_can_manage_student(fid, student["id"], subject_id):
                exec_db(
                    "INSERT INTO attendance (student_id, subject_id, date, status) VALUES (?,?,?,?)",
                    (student["id"], subject_id, att_date, status)
                )
                count += 1
        flash(f"Attendance recorded for {count} student(s).", "success")
        return redirect(url_for("faculty_attendance"))
    return render_template("faculty/attendance.html", my_subjects=my_subjects, students=students, today=date.today().isoformat())

@app.route("/faculty/notes", methods=["GET", "POST"])
@login_required("faculty")
def faculty_notes():
    fid = current_faculty_id()
    my_subjects = faculty_subjects_for(fid)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        subject_id = request.form.get("subject_id")
        file = request.files.get("file")
        valid_subject = query_db(
            "SELECT 1 FROM faculty_subjects WHERE faculty_id=? AND subject_id=?",
            (fid, subject_id), one=True
        )
        if title and subject_id and valid_subject and file and file.filename and allowed_file(file.filename):
            os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
            filename = secure_filename(f"{datetime.now().timestamp():.0f}_{file.filename}")
            file.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
            exec_db(
                "INSERT INTO notes (faculty_id, subject_id, title, filename) VALUES (?,?,?,?)",
                (fid, subject_id, title, filename)
            )
            flash("Note uploaded successfully.", "success")
        else:
            flash("Please provide a valid assigned subject and file.", "danger")
        return redirect(url_for("faculty_notes"))
    my_notes = query_db(
        """SELECT notes.*, subjects.name as subject_name FROM notes
           JOIN subjects ON subjects.id = notes.subject_id
           WHERE faculty_id = ? ORDER BY upload_date DESC""", (fid,)
    )
    return render_template("faculty/notes.html", my_subjects=my_subjects, my_notes=my_notes)

@app.route("/faculty/notes/delete/<int:note_id>")
@login_required("faculty")
def faculty_notes_delete(note_id):
    fid = current_faculty_id()
    note = query_db("SELECT * FROM notes WHERE id=? AND faculty_id=?", (note_id, fid), one=True)
    if note:
        try:
            os.remove(os.path.join(app.config["UPLOAD_FOLDER"], note["filename"]))
        except OSError:
            pass
        exec_db("DELETE FROM notes WHERE id = ?", (note_id,))
        flash("Note deleted.", "info")
    return redirect(url_for("faculty_notes"))


@app.route("/faculty/exams", methods=["GET", "POST"])
@login_required("faculty")
def faculty_exams():
    fid = current_faculty_id()
    my_subjects = faculty_subjects_for(fid)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        subject_id = request.form.get("subject_id")
        exam_date = request.form.get("exam_date")
        max_marks = request.form.get("max_marks", "100")
        assigned = query_db(
            "SELECT 1 FROM faculty_subjects WHERE faculty_id=? AND subject_id=?",
            (fid, subject_id), one=True
        )
        if title and subject_id and exam_date and assigned:
            exec_db(
                "INSERT INTO exams (subject_id, faculty_id, title, exam_date, max_marks) VALUES (?,?,?,?,?)",
                (subject_id, fid, title, exam_date, float(max_marks))
            )
            flash("Exam scheduled successfully.", "success")
        else:
            flash("Please select a subject assigned to you.", "danger")
        return redirect(url_for("faculty_exams"))
    my_exams = query_db(
        """SELECT exams.*, subjects.name as subject_name FROM exams
           JOIN subjects ON subjects.id = exams.subject_id
           WHERE faculty_id = ? ORDER BY exam_date ASC""", (fid,)
    )
    return render_template("faculty/exams.html", my_subjects=my_subjects, my_exams=my_exams)

@app.route("/faculty/exams/delete/<int:exam_id>")
@login_required("faculty")
def faculty_exams_delete(exam_id):
    fid = current_faculty_id()
    exec_db("DELETE FROM exams WHERE id=? AND faculty_id=?", (exam_id, fid))
    flash("Exam deleted.", "info")
    return redirect(url_for("faculty_exams"))


@app.route("/faculty/notifications", methods=["GET", "POST"])
@login_required("faculty")
def faculty_notifications():
    fid = current_faculty_id()

    # Only branches/years represented in the faculty's assigned subjects are offered.
    scope_rows = query_db(
        """SELECT DISTINCT branch_scope, academic_year
           FROM faculty_scopes
           WHERE faculty_id=?
           ORDER BY branch_scope, academic_year""",
        (fid,)
    )

    branches = sorted({
        r["branch_scope"]
        for r in scope_rows
        if r["branch_scope"]
    })

    years = ["1st Year", "2nd Year", "3rd Year"]

    if request.method == "POST":

        title = request.form.get("title", "").strip()
        message = request.form.get("message", "").strip()
        target_branch = request.form.get("target_branch", "ALL").strip() or "ALL"
        target_year = request.form.get("target_year", "ALL").strip() or "ALL"

        # Validate that the faculty actually covers the requested target.
        allowed = query_db(
            """SELECT 1 FROM faculty_scopes
               WHERE faculty_id=?
                 AND (lower(branch_scope)='all'
                      OR lower(branch_scope)=lower(?))
                 AND (upper(academic_year)='ALL'
                      OR academic_year=?)
               LIMIT 1""",
            (fid, target_branch, target_year),
            one=True
        )

        if title and message and allowed:

            # -------------------------------------------------
            # 1. Save notification in the database
            # -------------------------------------------------
            exec_db(
                """INSERT INTO notifications
                   (sender_role, sender_name, title, message,
                    target_role, target_branch, target_year)
                   VALUES ('faculty', ?, ?, ?, 'student', ?, ?)""",
                (
                    session.get("name"),
                    title,
                    message,
                    target_branch,
                    target_year
                )
            )

            # -------------------------------------------------
            # 2. Find students matching branch and year
            # -------------------------------------------------
            students = query_db(
                """SELECT users.email, users.name
                   FROM users
                   JOIN students ON students.user_id = users.id
                   WHERE users.role='student'
                     AND users.email IS NOT NULL
                     AND trim(users.email) != ''
                     AND (
                         lower(?)='all'
                         OR lower(students.department)=lower(?)
                     )
                     AND (
                         upper(?)='ALL'
                         OR students.academic_year=?
                     )""",
                (
                    target_branch,
                    target_branch,
                    target_year,
                    target_year
                )
            )

            # -------------------------------------------------
            # 3. Send email to every matching student
            # -------------------------------------------------
            email_count = 0

            for student in students:

                email_sent = send_email(
                    student["email"],
                    title,
                    message
                )

                if email_sent:
                    email_count += 1

            # -------------------------------------------------
            # 4. Show success message
            # -------------------------------------------------
            flash(
                f"Notification sent to selected students. "
                f"{email_count} email(s) sent successfully.",
                "success"
            )

        elif not allowed:

            flash(
                "You can only notify branches and years covered by your faculty assignments.",
                "danger"
            )

        else:

            flash(
                "Please enter a title and message.",
                "danger"
            )

        return redirect(url_for("faculty_notifications"))

    # ---------------------------------------------------------
    # Notifications already sent by this faculty
    # ---------------------------------------------------------
    sent = query_db(
        """SELECT *
           FROM notifications
           WHERE sender_role='faculty'
             AND sender_name=?
           ORDER BY created_at DESC""",
        (session.get("name"),)
    )

    return render_template(
        "faculty/notifications.html",
        sent=sent,
        branches=branches,
        years=years
    )

@app.route("/faculty/quizzes", methods=["GET", "POST"])
@login_required("faculty")
def faculty_quizzes():
    fid = current_faculty_id()
    my_subjects = faculty_subjects_for(fid)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        subject_id = request.form.get("subject_id")
        description = request.form.get("description", "").strip()
        start_time = request.form.get("start_time")
        end_time = request.form.get("end_time")
        duration_minutes = request.form.get("duration_minutes", "30")

        q_texts = request.form.getlist("question_text[]")
        opt_a = request.form.getlist("option_a[]")
        opt_b = request.form.getlist("option_b[]")
        opt_c = request.form.getlist("option_c[]")
        opt_d = request.form.getlist("option_d[]")
        correct = request.form.getlist("correct_option[]")
        marks = request.form.getlist("marks[]")

        valid_questions = [
            (t, a, b, c, d, corr, m) for t, a, b, c, d, corr, m in
            zip(q_texts, opt_a, opt_b, opt_c, opt_d, correct, marks) if t.strip()
        ]

        if not (title and subject_id and start_time and end_time):
            flash("Please fill in the quiz title, subject, and time window.", "danger")
        elif not valid_questions:
            flash("Add at least one question before saving the quiz.", "danger")
        elif end_time <= start_time:
            flash("End time must be after the start time.", "danger")
        else:
            assigned = query_db(
                "SELECT 1 FROM faculty_subjects WHERE faculty_id=? AND subject_id=?",
                (fid, subject_id), one=True
            )
            if not assigned:
                flash("Please select a subject assigned to you.", "danger")
                return redirect(url_for("faculty_quizzes"))
            quiz_id = exec_db(
                """INSERT INTO quizzes (subject_id, faculty_id, title, description,
                                        start_time, end_time, duration_minutes)
                   VALUES (?,?,?,?,?,?,?)""",
                (subject_id, fid, title, description, start_time, end_time, int(duration_minutes))
            )
            for t, a, b, c, d, corr, m in valid_questions:
                exec_db(
                    """INSERT INTO quiz_questions
                       (quiz_id, question_text, option_a, option_b, option_c, option_d, correct_option, marks)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (quiz_id, t.strip(), a.strip(), b.strip(), c.strip(), d.strip(),
                     corr, float(m) if m else 1)
                )
            flash(f"Online quiz '{title}' created with {len(valid_questions)} question(s).", "success")
        return redirect(url_for("faculty_quizzes"))

    my_quizzes = query_db(
        """SELECT quizzes.*, subjects.name as subject_name,
                  (SELECT COUNT(*) FROM quiz_questions WHERE quiz_questions.quiz_id = quizzes.id) as q_count,
                  (SELECT COUNT(*) FROM quiz_attempts WHERE quiz_attempts.quiz_id = quizzes.id
                     AND quiz_attempts.status IN ('submitted','expired')) as attempt_count,
                  (SELECT AVG(score*100.0/total_marks) FROM quiz_attempts
                     WHERE quiz_attempts.quiz_id = quizzes.id AND status='submitted') as avg_pct
           FROM quizzes JOIN subjects ON subjects.id = quizzes.subject_id
           WHERE faculty_id = ? ORDER BY start_time DESC""", (fid,)
    )
    return render_template(
        "faculty/quizzes.html", my_subjects=my_subjects, my_quizzes=my_quizzes, now_iso=now_str()
    )


@app.route("/faculty/quizzes/delete/<int:quiz_id>")
@login_required("faculty")
def faculty_quiz_delete(quiz_id):
    fid = current_faculty_id()
    exec_db("DELETE FROM quizzes WHERE id=? AND faculty_id=?", (quiz_id, fid))
    flash("Quiz deleted.", "info")
    return redirect(url_for("faculty_quizzes"))


@app.route("/faculty/quizzes/<int:quiz_id>/results")
@login_required("faculty")
def faculty_quiz_results(quiz_id):
    fid = current_faculty_id()
    quiz = query_db(
        """SELECT quizzes.*, subjects.name as subject_name FROM quizzes
           JOIN subjects ON subjects.id = quizzes.subject_id
           WHERE quizzes.id=? AND faculty_id=?""", (quiz_id, fid), one=True
    )
    if not quiz:
        abort(404)

    ensure_proctoring_table()
    rows = query_db(
        """SELECT students.id as student_id, users.name as student_name, students.roll_no,
                  students.department, students.academic_year,
                  quiz_attempts.id as attempt_id,
                  quiz_attempts.status, quiz_attempts.score, quiz_attempts.total_marks,
                  quiz_attempts.submitted_at,
                  COALESCE(
                      (SELECT COUNT(*) FROM quiz_violations qv
                       WHERE qv.attempt_id = quiz_attempts.id), 0
                  ) AS violation_count
           FROM students JOIN users ON users.id = students.user_id
           LEFT JOIN quiz_attempts ON quiz_attempts.student_id = students.id
                                    AND quiz_attempts.quiz_id = ?
           WHERE EXISTS (
               SELECT 1 FROM faculty_scopes fs
               JOIN subjects su ON su.id=?
               WHERE fs.faculty_id=?
                 AND (lower(fs.branch_scope)='all' OR lower(fs.branch_scope)=lower(COALESCE(students.department,'')))
                 AND (upper(fs.academic_year)='ALL' OR fs.academic_year=COALESCE(students.academic_year,''))
                 AND (lower(COALESCE(su.branch_scope,su.department,''))='all'
                      OR lower(COALESCE(su.branch_scope,su.department,''))=lower(COALESCE(students.department,'')))
                 AND (COALESCE(su.academic_year,'ALL')='ALL'
                      OR COALESCE(su.academic_year,'ALL')=COALESCE(students.academic_year,''))
           )
           ORDER BY users.name""", (quiz_id, quiz["subject_id"], fid)
    )

    scored = [r for r in rows if r["status"] in ("submitted", "expired") and r["total_marks"]]
    stats = {
        "attempted": len(scored),
        "not_attempted": len(rows) - len([r for r in rows if r["status"]]),
        "average": round(sum(r["score"] / r["total_marks"] * 100 for r in scored) / len(scored), 1) if scored else 0,
        "highest": round(max((r["score"] / r["total_marks"] * 100 for r in scored), default=0), 1),
        "lowest": round(min((r["score"] / r["total_marks"] * 100 for r in scored), default=0), 1),
    }

    return render_template("faculty/quiz_results.html", quiz=quiz, rows=rows, stats=stats)


# ===========================================================================
# ADMIN ROUTES
# ===========================================================================
@app.route("/admin/dashboard")
@login_required("admin")
def admin_dashboard():
    counts = {
        "students": query_db("SELECT COUNT(*) c FROM students", one=True)["c"],
        "faculty": query_db("SELECT COUNT(*) c FROM faculty", one=True)["c"],
        "subjects": query_db("SELECT COUNT(*) c FROM subjects", one=True)["c"],
        "notes": query_db("SELECT COUNT(*) c FROM notes", one=True)["c"],
    }
    recent_notifications = query_db("SELECT * FROM notifications ORDER BY created_at DESC LIMIT 5")
    return render_template("admin/dashboard.html", counts=counts, recent_notifications=recent_notifications)


@app.route("/admin/students", methods=["GET", "POST"])
@login_required("admin")
def admin_students():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            name = request.form.get("name", "").strip()
            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip()
            roll_no = request.form.get("roll_no", "").strip()
            class_name = request.form.get("class_name", "").strip()
            department = request.form.get("department", "").strip()
            academic_year = normalize_year(request.form.get("academic_year", "").strip() or class_name)
            password = request.form.get("password", "student123")
            if name and username and roll_no:
                try:
                    uid = exec_db(
                        "INSERT INTO users (username, password, role, name, email) VALUES (?,?,?,?,?)",
                        (username, generate_password_hash(password), "student", name, email)
                    )
                    exec_db(
                        "INSERT INTO students (user_id, roll_no, class_name, department, academic_year) VALUES (?,?,?,?,?)",
                        (uid, roll_no, class_name, department, academic_year)
                    )
                    flash(f"Student {name} added successfully.", "success")
                except sqlite3.IntegrityError:
                    flash("Username or roll number already exists.", "danger")
            else:
                flash("Name, username, and roll number are required.", "danger")
        elif action == "delete":
            student_id = request.form.get("student_id")
            student = query_db("SELECT * FROM students WHERE id=?", (student_id,), one=True)
            if student:
                exec_db("DELETE FROM users WHERE id=?", (student["user_id"],))
                flash("Student removed.", "info")
        return redirect(url_for("admin_students"))

    students = query_db(
        """SELECT students.*, users.name, users.email, users.username FROM students
           JOIN users ON users.id = students.user_id
           ORDER BY CASE WHEN students.academic_year='1st Year' THEN 1
                         WHEN students.academic_year='2nd Year' THEN 2
                         WHEN students.academic_year='3rd Year' THEN 3 ELSE 4 END,
                    lower(students.department), users.name"""
    )
    return render_template("admin/students.html", students=students)


@app.route("/admin/faculty", methods=["GET", "POST"])
@login_required("admin")
def admin_faculty():
    subjects = query_db("SELECT * FROM subjects ORDER BY name")
    branch_values = query_db("""
        SELECT DISTINCT department AS branch FROM students
        WHERE department IS NOT NULL AND trim(department)!=''
        UNION
        SELECT DISTINCT department AS branch FROM subjects
        WHERE department IS NOT NULL AND trim(department)!=''
        ORDER BY branch
    """)
    branches = [r["branch"] for r in branch_values if r["branch"]]
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            name = request.form.get("name", "").strip()
            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip()
            department = request.form.get("department", "").strip()
            password = request.form.get("password", "faculty123")
            subject_ids = request.form.getlist("subject_ids")
            selected_branches = request.form.getlist("branch_scopes") or ["ALL"]
            selected_years = request.form.getlist("academic_years") or ["ALL"]
            if name and username:
                try:
                    uid = exec_db(
                        "INSERT INTO users (username, password, role, name, email) VALUES (?,?,?,?,?)",
                        (username, generate_password_hash(password), "faculty", name, email)
                    )
                    fid = exec_db(
                        "INSERT INTO faculty (user_id, department) VALUES (?,?)", (uid, department)
                    )
                    for sub_id in subject_ids:
                        exec_db(
                            "INSERT INTO faculty_subjects (faculty_id, subject_id) VALUES (?,?)",
                            (fid, sub_id)
                        )
                    for branch in selected_branches:
                        for year in selected_years:
                            exec_db(
                                "INSERT OR IGNORE INTO faculty_scopes(faculty_id, branch_scope, academic_year) VALUES (?,?,?)",
                                (fid, branch, year)
                            )
                    flash(f"Faculty {name} added successfully.", "success")
                except sqlite3.IntegrityError:
                    flash("Username already exists.", "danger")
            else:
                flash("Name and username are required.", "danger")
        elif action == "delete":
            faculty_id = request.form.get("faculty_id")
            faculty = query_db("SELECT * FROM faculty WHERE id=?", (faculty_id,), one=True)
            if faculty:
                exec_db("DELETE FROM users WHERE id=?", (faculty["user_id"],))
                flash("Faculty removed.", "info")
        return redirect(url_for("admin_faculty"))

    faculty_list = query_db(
        """SELECT faculty.*, users.name, users.email, users.username FROM faculty
           JOIN users ON users.id = faculty.user_id ORDER BY users.name"""
    )
    faculty_subjects_map = {}
    faculty_scopes_map = {}
    for f in faculty_list:
        subs = query_db(
            """SELECT subjects.name FROM subjects
               JOIN faculty_subjects ON faculty_subjects.subject_id = subjects.id
               WHERE faculty_subjects.faculty_id = ? ORDER BY subjects.name""", (f["id"],)
        )
        scopes = query_db(
            """SELECT branch_scope, academic_year FROM faculty_scopes
               WHERE faculty_id=? ORDER BY branch_scope, academic_year""", (f["id"],)
        )
        faculty_subjects_map[f["id"]] = ", ".join(s["name"] for s in subs) or "—"
        faculty_scopes_map[f["id"]] = ", ".join(
            f"{s['academic_year']} — {s['branch_scope']}" for s in scopes
        ) or "—"

    return render_template(
        "admin/faculty.html", faculty_list=faculty_list, subjects=subjects,
        branches=branches, faculty_subjects_map=faculty_subjects_map,
        faculty_scopes_map=faculty_scopes_map
    )

@app.route("/admin/subjects", methods=["GET", "POST"])
@login_required("admin")
def admin_subjects():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            name = request.form.get("name", "").strip()
            code = request.form.get("code", "").strip()
            department = request.form.get("department", "").strip()
            branch_scope = request.form.get("branch_scope", "ALL").strip() or "ALL"
            academic_year = normalize_year(request.form.get("academic_year", "ALL").strip() or "ALL")
            if name and code:
                try:
                    exec_db(
                        """INSERT INTO subjects (name, code, department, academic_year, branch_scope)
                           VALUES (?,?,?,?,?)""",
                        (name, code, department, academic_year, branch_scope)
                    )
                    flash(f"Subject {name} added.", "success")
                except sqlite3.IntegrityError:
                    flash("Subject code already exists.", "danger")
        elif action == "delete":
            subject_id = request.form.get("subject_id")
            exec_db("DELETE FROM subjects WHERE id=?", (subject_id,))
            flash("Subject removed.", "info")
        return redirect(url_for("admin_subjects"))

    subjects = query_db("SELECT * FROM subjects ORDER BY name")
    branch_values = query_db("""
        SELECT DISTINCT department AS branch FROM students
        WHERE department IS NOT NULL AND trim(department)!=''
        UNION
        SELECT DISTINCT department AS branch FROM subjects
        WHERE department IS NOT NULL AND trim(department)!=''
        ORDER BY branch
    """)
    branches = [r["branch"] for r in branch_values if r["branch"]]
    return render_template("admin/subjects.html", subjects=subjects, branches=branches)

@app.route("/admin/college", methods=["GET", "POST"])
@login_required("admin")
def admin_college():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        address = request.form.get("address", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        website = request.form.get("website", "").strip()
        existing = query_db("SELECT * FROM college_info LIMIT 1", one=True)
        if existing:
            exec_db(
                "UPDATE college_info SET name=?, address=?, phone=?, email=?, website=? WHERE id=?",
                (name, address, phone, email, website, existing["id"])
            )
        else:
            exec_db(
                "INSERT INTO college_info (name, address, phone, email, website) VALUES (?,?,?,?,?)",
                (name, address, phone, email, website)
            )
        flash("College information updated.", "success")
        return redirect(url_for("admin_college"))

    college = query_db("SELECT * FROM college_info LIMIT 1", one=True)
    return render_template("admin/college.html", college=college)


@app.route("/admin/notifications", methods=["GET", "POST"])
@login_required("admin")
def admin_notifications():

    if request.method == "POST":

        title = request.form.get("title", "").strip()
        message = request.form.get("message", "").strip()
        target_role = request.form.get("target_role", "all").strip().lower()

        if title and message:

            # -------------------------------------------------
            # 1. Save notification in database
            # -------------------------------------------------
            exec_db(
                """INSERT INTO notifications
                   (sender_role, sender_name, title, message, target_role)
                   VALUES ('admin', ?, ?, ?, ?)""",
                (
                    session.get("name"),
                    title,
                    message,
                    target_role
                )
            )

            # -------------------------------------------------
            # 2. Get email recipients
            # -------------------------------------------------
            if target_role == "faculty":

                recipients = query_db(
                    """SELECT email, name
                       FROM users
                       WHERE role='faculty'
                         AND email IS NOT NULL
                         AND trim(email) != ''"""
                )

            elif target_role == "student":

                recipients = query_db(
                    """SELECT email, name
                       FROM users
                       WHERE role='student'
                         AND email IS NOT NULL
                         AND trim(email) != ''"""
                )

            else:
                # "all" / "everyone"
                recipients = query_db(
                    """SELECT email, name
                       FROM users
                       WHERE role IN ('student', 'faculty')
                         AND email IS NOT NULL
                         AND trim(email) != ''"""
                )

            # -------------------------------------------------
            # 3. Send email
            # -------------------------------------------------
            email_count = 0

            for user in recipients:

                if send_email(
                    user["email"],
                    title,
                    message
                ):
                    email_count += 1

            flash(
                f"Notification sent to everyone. "
                f"{email_count} email(s) sent successfully.",
                "success"
            )

        else:
            flash(
                "Please enter a title and message.",
                "danger"
            )

        return redirect(url_for("admin_notifications"))

    notifications = query_db(
        "SELECT * FROM notifications ORDER BY created_at DESC"
    )

    return render_template(
        "admin/notifications.html",
        notifications=notifications
    )
@app.route("/admin/notifications/delete/<int:notif_id>")
@login_required("admin")
def admin_notifications_delete(notif_id):
    exec_db("DELETE FROM notifications WHERE id=?", (notif_id,))
    flash("Notification deleted.", "info")
    return redirect(url_for("admin_notifications"))

# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if not os.path.exists(DB_PATH):
        print("No database found — run `python seed.py` first to create demo data.")
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    app.run(debug=True, host="0.0.0.0", port=5000)
