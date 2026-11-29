"""
Smart Study Planner - Flask backend
===================================
This file contains the server. It does three jobs:

1. Serves the HTML page (templates/index.html).
2. Stores all data in a SQLite database file (study_planner.db).
3. Provides JSON APIs that the browser's JavaScript calls.

Beginner note:
  A "route" is a URL. When the browser asks for that URL, Flask runs the
  function directly below the @app... decorator and sends back the result.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, time, timedelta

from flask import Flask, g, jsonify, render_template, request
from werkzeug.exceptions import BadRequest

# ---------------------------------------------------------------------------
# Basic setup
# ---------------------------------------------------------------------------

app = Flask(__name__)
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "study_planner.db")


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db():
    """Open one database connection per request and reuse it (via flask.g)."""
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    """Close the connection when the request is finished."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Create the tables if they do not exist yet."""
    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS profile (
            id           INTEGER PRIMARY KEY CHECK (id = 1),
            name         TEXT NOT NULL DEFAULT 'Student',
            course       TEXT NOT NULL DEFAULT '',
            semester     TEXT NOT NULL DEFAULT '',
            daily_hours  REAL NOT NULL DEFAULT 4,
            target_gpa   REAL NOT NULL DEFAULT 3.5,
            accent       TEXT NOT NULL DEFAULT '#6d5dfc',
            updated_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS subjects (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            code       TEXT NOT NULL DEFAULT '',
            color      TEXT NOT NULL DEFAULT '#6d5dfc',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS topics (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id     INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
            name           TEXT NOT NULL,
            estimated_hours REAL NOT NULL DEFAULT 2,
            completed      INTEGER NOT NULL DEFAULT 0,
            created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS events (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            title      TEXT NOT NULL,
            kind       TEXT NOT NULL CHECK (kind IN ('exam', 'assignment')),
            subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
            due_date   TEXT NOT NULL,
            notes      TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            title      TEXT NOT NULL,
            subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
            due_date   TEXT NOT NULL DEFAULT '',
            priority   TEXT NOT NULL DEFAULT 'medium',
            completed  INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS timetable (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            date       TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time   TEXT NOT NULL,
            subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
            topic_id   INTEGER REFERENCES topics(id) ON DELETE SET NULL,
            title      TEXT NOT NULL,
            completed  INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS focus_sessions (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            date       TEXT NOT NULL,
            minutes    INTEGER NOT NULL,
            subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_topics_subject ON topics(subject_id);
        CREATE INDEX IF NOT EXISTS idx_events_due ON events(due_date);
        CREATE INDEX IF NOT EXISTS idx_timetable_date ON timetable(date);
        CREATE INDEX IF NOT EXISTS idx_focus_date ON focus_sessions(date);
        """
    )
    db.execute(
        "INSERT OR IGNORE INTO profile (id, name, course, semester, daily_hours, target_gpa, accent) "
        "VALUES (1, 'Student', '', '', 4, 3.5, '#6d5dfc')"
    )
    db.commit()
    db.close()


def rows_to_list(rows):
    """sqlite3.Row objects cannot be sent as JSON, so convert to dictionaries."""
    return [dict(row) for row in rows]


def body():
    """Read and validate the JSON body sent by JavaScript."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Please send a valid JSON object.")
    return data


def clean_text(value, fallback="", max_length=200):
    if value is None:
        return fallback
    text = str(value).strip()
    return text[:max_length] if text else fallback


def parse_date(value, fallback=None):
    """Accept YYYY-MM-DD and return a date object."""
    if not value:
        return fallback
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise BadRequest("Invalid date. Use YYYY-MM-DD.")


def parse_datetime(value):
    """Accept a datetime-local string and return a datetime object."""
    if not value:
        raise BadRequest("A due date is required.")
    text = str(value).strip().replace("Z", "")
    try:
        if len(text) == 10:  # date only -> end of that day
            return datetime.combine(date.fromisoformat(text), time(23, 59))
        return datetime.fromisoformat(text)
    except ValueError:
        raise BadRequest("Invalid due date.")


def countdown(due_text):
    """Turn an ISO date into a human-readable countdown."""
    if not due_text:
        return {"label": "No date", "days": None, "overdue": False}
    due = parse_datetime(due_text)
    today = date.today()
    days = (due.date() - today).days
    if days < 0:
        return {"label": f"Overdue by {abs(days)}d", "days": days, "overdue": True}
    if days == 0:
        return {"label": "Due today", "days": 0, "overdue": False}
    if days == 1:
        return {"label": "Tomorrow", "days": 1, "overdue": False}
    return {"label": f"In {days} days", "days": days, "overdue": False}


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# Bootstrap: everything the page needs on first load
# ---------------------------------------------------------------------------

@app.get("/api/bootstrap")
def bootstrap():
    db = get_db()
    today = date.today().isoformat()
    data = {
        "profile": dict(db.execute("SELECT * FROM profile WHERE id = 1").fetchone()),
        "subjects": rows_to_list(db.execute("SELECT * FROM subjects ORDER BY id DESC")),
        "topics": rows_to_list(db.execute("SELECT * FROM topics ORDER BY id")),
        "events": rows_to_list(
            db.execute(
                "SELECT e.*, s.name AS subject_name, s.color AS subject_color "
                "FROM events e LEFT JOIN subjects s ON s.id = e.subject_id "
                "ORDER BY e.due_date"
            )
        ),
        "tasks": rows_to_list(
            db.execute(
                "SELECT t.*, s.name AS subject_name, s.color AS subject_color "
                "FROM tasks t LEFT JOIN subjects s ON s.id = t.subject_id "
                "ORDER BY t.completed, t.due_date, t.id DESC"
            )
        ),
        "timetable": rows_to_list(
            db.execute(
                "SELECT tt.*, s.name AS subject_name, s.color AS subject_color "
                "FROM timetable tt LEFT JOIN subjects s ON s.id = tt.subject_id "
                "WHERE tt.date = ? ORDER BY tt.start_time",
                (today,),
            )
        ),
        "today_timetable": rows_to_list(
            db.execute(
                "SELECT tt.*, s.name AS subject_name, s.color AS subject_color "
                "FROM timetable tt LEFT JOIN subjects s ON s.id = tt.subject_id "
                "WHERE tt.date = ? ORDER BY tt.start_time",
                (today,),
            )
        ),
        "focus_sessions": rows_to_list(
            db.execute("SELECT * FROM focus_sessions ORDER BY created_at DESC LIMIT 30")
        ),
    }
    data["summary"] = build_summary(db, data)
    return jsonify(data)


def build_summary(db, data):
    """Small statistics used by the dashboard and progress charts."""
    topics = data["topics"]
    today = date.today()

    future_events = []
    for event in data["events"]:
        info = countdown(event["due_date"])
        if info["days"] is not None and info["days"] >= 0:
            future_events.append({**event, "countdown": info})
    future_events.sort(key=lambda item: item["due_date"])

    subject_progress = []
    for subject in data["subjects"]:
        subject_topics = [t for t in topics if t["subject_id"] == subject["id"]]
        done = sum(1 for t in subject_topics if t["completed"])
        subject_progress.append(
            {
                "id": subject["id"],
                "name": subject["name"],
                "color": subject["color"],
                "total": len(subject_topics),
                "done": done,
                "percent": round(done / len(subject_topics) * 100) if subject_topics else 0,
            }
        )

    weekly_focus = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        minutes = db.execute(
            "SELECT COALESCE(SUM(minutes), 0) FROM focus_sessions WHERE date = ?",
            (day.isoformat(),),
        ).fetchone()[0]
        weekly_focus.append(
            {"date": day.isoformat(), "label": day.strftime("%a"), "minutes": minutes}
        )

    completed_tasks = sum(1 for task in data["tasks"] if task["completed"])
    today_entries = data["timetable"]
    return {
        "subject_count": len(data["subjects"]),
        "topic_total": len(topics),
        "topic_done": sum(1 for t in topics if t["completed"]),
        "task_total": len(data["tasks"]),
        "task_pending": sum(1 for t in data["tasks"] if not t["completed"]),
        "task_done": completed_tasks,
        "progress_percent": round(sum(1 for t in topics if t["completed"]) / len(topics) * 100)
        if topics
        else 0,
        "upcoming_events": future_events[:6],
        "nearest_event": future_events[0] if future_events else None,
        "subject_progress": subject_progress,
        "weekly_focus": weekly_focus,
        "today_slots": len(today_entries),
        "today_slots_done": sum(1 for slot in today_entries if slot["completed"]),
        "today_focus_minutes": sum(
            s["minutes"] for s in data["focus_sessions"] if s["date"] == today.isoformat()
        ),
    }


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------

@app.get("/api/profile")
def get_profile():
    return jsonify(dict(get_db().execute("SELECT * FROM profile WHERE id = 1").fetchone()))


@app.put("/api/profile")
def update_profile():
    data = body()
    hours = float(data.get("daily_hours", 4) or 0)
    if not 0.5 <= hours <= 16:
        raise BadRequest("Study hours must be between 0.5 and 16.")
    gpa = float(data.get("target_gpa", 0) or 0)
    if not 0 <= gpa <= 4:
        raise BadRequest("Target GPA must be between 0 and 4.")

    get_db().execute(
        """UPDATE profile SET name = ?, course = ?, semester = ?, daily_hours = ?,
           target_gpa = ?, accent = ?, updated_at = CURRENT_TIMESTAMP WHERE id = 1""",
        (
            clean_text(data.get("name"), "Student", 80),
            clean_text(data.get("course"), max_length=120),
            clean_text(data.get("semester"), max_length=60),
            hours,
            gpa,
            clean_text(data.get("accent"), "#6d5dfc", 20),
        ),
    )
    get_db().commit()
    return jsonify({"message": "Profile saved successfully."})


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------

@app.get("/api/subjects")
def get_subjects():
    return jsonify(rows_to_list(get_db().execute("SELECT * FROM subjects ORDER BY id DESC")))


@app.post("/api/subjects")
def add_subject():
    data = body()
    name = clean_text(data.get("name"), max_length=100)
    if not name:
        raise BadRequest("Subject name is required.")
    db = get_db()
    cursor = db.execute(
        "INSERT INTO subjects (name, code, color) VALUES (?, ?, ?)",
        (name, clean_text(data.get("code"), max_length=30), clean_text(data.get("color"), "#6d5dfc", 20)),
    )
    db.commit()
    return jsonify({"id": cursor.lastrowid, "message": "Subject added."}), 201


@app.put("/api/subjects/<int:subject_id>")
def edit_subject(subject_id):
    data = body()
    name = clean_text(data.get("name"), max_length=100)
    if not name:
        raise BadRequest("Subject name is required.")
    db = get_db()
    if not db.execute("SELECT 1 FROM subjects WHERE id = ?", (subject_id,)).fetchone():
        raise BadRequest("Subject not found.")
    db.execute(
        "UPDATE subjects SET name = ?, code = ?, color = ? WHERE id = ?",
        (
            name,
            clean_text(data.get("code"), max_length=30),
            clean_text(data.get("color"), "#6d5dfc", 20),
            subject_id,
        ),
    )
    db.commit()
    return jsonify({"message": "Subject updated."})


@app.delete("/api/subjects/<int:subject_id>")
def delete_subject(subject_id):
    db = get_db()
    db.execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
    db.commit()
    return jsonify({"message": "Subject and its topics were deleted."})


# ---------------------------------------------------------------------------
# Topics
# ---------------------------------------------------------------------------

@app.get("/api/topics")
def get_topics():
    return jsonify(rows_to_list(get_db().execute("SELECT * FROM topics ORDER BY id")))


@app.post("/api/topics")
def add_topic():
    data = body()
    name = clean_text(data.get("name"), max_length=150)
    if not name:
        raise BadRequest("Topic name is required.")
    subject_id = data.get("subject_id")
    db = get_db()
    if not db.execute("SELECT 1 FROM subjects WHERE id = ?", (subject_id,)).fetchone():
        raise BadRequest("Please choose a valid subject.")
    hours = float(data.get("estimated_hours", 2) or 0)
    if not 0.25 <= hours <= 50:
        raise BadRequest("Estimated hours must be between 0.25 and 50.")
    cursor = db.execute(
        "INSERT INTO topics (subject_id, name, estimated_hours) VALUES (?, ?, ?)",
        (subject_id, name, hours),
    )
    db.commit()
    return jsonify({"id": cursor.lastrowid, "message": "Topic added."}), 201


@app.put("/api/topics/<int:topic_id>")
def edit_topic(topic_id):
    data = body()
    name = clean_text(data.get("name"), max_length=150)
    hours = float(data.get("estimated_hours", 2) or 0)
    if not name or not 0.25 <= hours <= 50:
        raise BadRequest("Enter a topic name and 0.25-50 estimated hours.")
    db = get_db()
    db.execute(
        "UPDATE topics SET name = ?, estimated_hours = ?, subject_id = ? WHERE id = ?",
        (name, hours, data.get("subject_id"), topic_id),
    )
    db.commit()
    return jsonify({"message": "Topic updated."})


@app.patch("/api/topics/<int:topic_id>")
def toggle_topic(topic_id):
    db = get_db()
    db.execute(
        "UPDATE topics SET completed = CASE completed WHEN 1 THEN 0 ELSE 1 END WHERE id = ?",
        (topic_id,),
    )
    db.commit()
    return jsonify({"message": "Topic status updated."})


@app.delete("/api/topics/<int:topic_id>")
def delete_topic(topic_id):
    db = get_db()
    db.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
    db.commit()
    return jsonify({"message": "Topic deleted."})


# ---------------------------------------------------------------------------
# Exams and assignments (events)
# ---------------------------------------------------------------------------

@app.get("/api/events")
def get_events():
    return jsonify(rows_to_list(get_db().execute("SELECT * FROM events ORDER BY due_date")))


@app.post("/api/events")
def add_event():
    data = body()
    title = clean_text(data.get("title"), max_length=150)
    kind = data.get("kind", "exam")
    if not title:
        raise BadRequest("Title is required.")
    if kind not in ("exam", "assignment"):
        raise BadRequest("Type must be exam or assignment.")
    due = parse_datetime(data.get("due_date")).isoformat(timespec="minutes")
    db = get_db()
    cursor = db.execute(
        "INSERT INTO events (title, kind, subject_id, due_date, notes) VALUES (?, ?, ?, ?, ?)",
        (title, kind, data.get("subject_id") or None, due, clean_text(data.get("notes"), max_length=400)),
    )
    db.commit()
    return jsonify({"id": cursor.lastrowid, "message": "Deadline added."}), 201


@app.put("/api/events/<int:event_id>")
def edit_event(event_id):
    data = body()
    kind = data.get("kind", "exam")
    if not clean_text(data.get("title")) or kind not in ("exam", "assignment"):
        raise BadRequest("Enter a title and a valid type.")
    db = get_db()
    db.execute(
        "UPDATE events SET title = ?, kind = ?, subject_id = ?, due_date = ?, notes = ? WHERE id = ?",
        (
            clean_text(data.get("title"), max_length=150),
            kind,
            data.get("subject_id") or None,
            parse_datetime(data.get("due_date")).isoformat(timespec="minutes"),
            clean_text(data.get("notes"), max_length=400),
            event_id,
        ),
    )
    db.commit()
    return jsonify({"message": "Deadline updated."})


@app.delete("/api/events/<int:event_id>")
def delete_event(event_id):
    db = get_db()
    db.execute("DELETE FROM events WHERE id = ?", (event_id,))
    db.commit()
    return jsonify({"message": "Deadline deleted."})


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

@app.get("/api/tasks")
def get_tasks():
    return jsonify(rows_to_list(get_db().execute("SELECT * FROM tasks ORDER BY id DESC")))


@app.post("/api/tasks")
def add_task():
    data = body()
    title = clean_text(data.get("title"), max_length=150)
    if not title:
        raise BadRequest("Task title is required.")
    due = data.get("due_date")
    if due:
        due = parse_datetime(due).isoformat(timespec="minutes")
    priority = data.get("priority", "medium")
    if priority not in ("low", "medium", "high"):
        priority = "medium"
    db = get_db()
    cursor = db.execute(
        "INSERT INTO tasks (title, subject_id, due_date, priority) VALUES (?, ?, ?, ?)",
        (title, data.get("subject_id") or None, due or "", priority),
    )
    db.commit()
    return jsonify({"id": cursor.lastrowid, "message": "Task added."}), 201


@app.patch("/api/tasks/<int:task_id>")
def toggle_task(task_id):
    db = get_db()
    db.execute(
        "UPDATE tasks SET completed = CASE completed WHEN 1 THEN 0 ELSE 1 END WHERE id = ?",
        (task_id,),
    )
    db.commit()
    return jsonify({"message": "Task status updated."})


@app.delete("/api/tasks/<int:task_id>")
def delete_task(task_id):
    db = get_db()
    db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    db.commit()
    return jsonify({"message": "Task deleted."})


# ---------------------------------------------------------------------------
# Timetable
# ---------------------------------------------------------------------------

@app.get("/api/timetable")
def get_timetable():
    day = request.args.get("date", date.today().isoformat())
    parse_date(day)
    return jsonify(
        rows_to_list(
            get_db().execute(
                "SELECT tt.*, s.name AS subject_name, s.color AS subject_color "
                "FROM timetable tt LEFT JOIN subjects s ON s.id = tt.subject_id "
                "WHERE tt.date = ? ORDER BY tt.start_time",
                (day,),
            )
        )
    )


def minutes_to_time(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


@app.post("/api/timetable/generate")
def generate_timetable():
    """
    Build a study plan for one day.

    The idea is simple:
      - Each study block is 50 minutes long, followed by a 10 minute break.
      - Topics connected to the nearest exam/assignment are placed first.
      - If there are not enough topics, revision blocks fill the remaining time.
      - Finished blocks from a previous plan are never deleted.
    """
    data = body()
    day_value = data.get("date") or date.today().isoformat()
    day = parse_date(day_value) or date.today()
    day_string = day.isoformat()

    try:
        hours = float(data.get("hours", 4) or 0)
    except (TypeError, ValueError):
        raise BadRequest("Hours must be a number.")
    if not 0.5 <= hours <= 16:
        raise BadRequest("Choose between 0.5 and 16 study hours.")

    db = get_db()

    # Keep finished blocks; remove only the ones that were not done yet.
    kept = rows_to_list(
        db.execute(
            "SELECT * FROM timetable WHERE date = ? AND completed = 1 ORDER BY start_time",
            (day_string,),
        )
    )
    db.execute("DELETE FROM timetable WHERE date = ? AND completed = 0", (day_string,))

    # Work out where the new blocks should start (after a 10 minute break).
    latest_minutes = 9 * 60
    for item in kept:
        hh, mm = map(int, item["end_time"].split(":"))
        latest_minutes = max(latest_minutes, hh * 60 + mm + 10)

    # Each block uses 50 minutes of study + 10 minutes of break = 1 hour.
    # Blocks already finished still count towards today's chosen hours.
    slot_count = max(0, int(hours) - len(kept))
    topics = rows_to_list(
        db.execute(
            "SELECT t.*, s.name AS subject_name FROM topics t "
            "JOIN subjects s ON s.id = t.subject_id WHERE t.completed = 0"
        )
    )

    # Urgency = earliest deadline of a topic's subject (exams and assignments).
    def urgency(topic):
        due = db.execute(
            "SELECT MIN(due_date) FROM events WHERE subject_id = ? AND due_date >= ?",
            (topic["subject_id"], datetime.combine(date.today(), time.min).isoformat()),
        ).fetchone()[0]
        return (due or "9999-12-31T00:00", float(topic["estimated_hours"]), topic["id"])

    topics.sort(key=urgency)

    created = 0
    for index in range(slot_count):
        start = latest_minutes + index * 60
        end = min(start + 50, 24 * 60 - 1)
        topic = topics[index] if index < len(topics) else None
        if topic:
            title = topic["name"]
            subject_id = topic["subject_id"]
            topic_id = topic["id"]
        else:
            title = "Revision & practice"
            subject_id = None
            topic_id = None
        db.execute(
            """INSERT INTO timetable (date, start_time, end_time, subject_id, topic_id, title)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                day_string,
                minutes_to_time(start),
                minutes_to_time(end),
                subject_id,
                topic_id,
                title,
            ),
        )
        created += 1

    db.commit()
    entries = rows_to_list(
        db.execute(
            "SELECT tt.*, s.name AS subject_name, s.color AS subject_color "
            "FROM timetable tt LEFT JOIN subjects s ON s.id = tt.subject_id "
            "WHERE tt.date = ? ORDER BY tt.start_time",
            (day_string,),
        )
    )
    return jsonify(
        {
            "date": day_string,
            "entries": entries,
            "message": f"Created {created} study blocks for {day.strftime('%d %b')}.",
        }
    )


@app.patch("/api/timetable/<int:slot_id>")
def toggle_slot(slot_id):
    db = get_db()
    db.execute(
        "UPDATE timetable SET completed = CASE completed WHEN 1 THEN 0 ELSE 1 END WHERE id = ?",
        (slot_id,),
    )
    db.commit()
    return jsonify({"message": "Study block updated."})


@app.delete("/api/timetable/<int:slot_id>")
def delete_slot(slot_id):
    db = get_db()
    db.execute("DELETE FROM timetable WHERE id = ?", (slot_id,))
    db.commit()
    return jsonify({"message": "Study block removed."})


# ---------------------------------------------------------------------------
# Focus timer sessions
# ---------------------------------------------------------------------------

@app.get("/api/focus-sessions")
def get_focus_sessions():
    return jsonify(rows_to_list(get_db().execute("SELECT * FROM focus_sessions ORDER BY id DESC LIMIT 30")))


@app.post("/api/focus-sessions")
def add_focus_session():
    data = body()
    minutes = int(data.get("minutes", 25) or 0)
    if not 1 <= minutes <= 240:
        raise BadRequest("Session length must be between 1 and 240 minutes.")
    day = parse_date(data.get("date"), date.today()) or date.today()
    db = get_db()
    cursor = db.execute(
        "INSERT INTO focus_sessions (date, minutes, subject_id) VALUES (?, ?, ?)",
        (day.isoformat(), minutes, data.get("subject_id") or None),
    )
    db.commit()
    return jsonify({"id": cursor.lastrowid, "message": "Focus session saved. Great work!"}), 201


# ---------------------------------------------------------------------------
# Demo data / reset (handy for trying the app out)
# ---------------------------------------------------------------------------

@app.post("/api/demo/seed")
def seed_demo():
    db = get_db()
    today = date.today()
    db.execute("DELETE FROM timetable")
    db.execute("DELETE FROM focus_sessions")
    db.execute("DELETE FROM tasks")
    db.execute("DELETE FROM events")
    db.execute("DELETE FROM topics")
    db.execute("DELETE FROM subjects")

    subject_rows = [
        ("Mathematics", "MATH-201", "#6d5dfc"),
        ("Computer Science", "CS-301", "#14b8a6"),
        ("Physics", "PHY-105", "#f59e0b"),
    ]
    subject_ids = []
    for name, code, color in subject_rows:
        cur = db.execute(
            "INSERT INTO subjects (name, code, color) VALUES (?, ?, ?)", (name, code, color)
        )
        subject_ids.append(cur.lastrowid)

    topic_rows = [
        (subject_ids[0], "Linear equations and matrices", 3),
        (subject_ids[0], "Calculus: derivatives", 2),
        (subject_ids[0], "Probability basics", 2),
        (subject_ids[1], "Data structures: trees", 3),
        (subject_ids[1], "Database normalization", 2),
        (subject_ids[2], "Thermodynamics laws", 2),
        (subject_ids[2], "Wave optics", 3),
    ]
    for subject_id, name, hours in topic_rows:
        db.execute(
            "INSERT INTO topics (subject_id, name, estimated_hours) VALUES (?, ?, ?)",
            (subject_id, name, hours),
        )

    event_rows = [
        ("Mathematics mid-term", "exam", subject_ids[0], today + timedelta(days=3)),
        ("Database project submission", "assignment", subject_ids[1], today + timedelta(days=6)),
        ("Physics quiz", "exam", subject_ids[2], today + timedelta(days=10)),
    ]
    for title, kind, subject_id, due in event_rows:
        db.execute(
            "INSERT INTO events (title, kind, subject_id, due_date) VALUES (?, ?, ?, ?)",
            (title, kind, subject_id, datetime.combine(due, time(23, 59)).isoformat()),
        )

    for title, priority in [
        ("Review lecture notes", "high"),
        ("Complete practice set 4", "medium"),
        ("Group meeting for project", "low"),
    ]:
        db.execute("INSERT INTO tasks (title, priority) VALUES (?, ?)", (title, priority))

    for offset in range(7):
        day = today - timedelta(days=offset)
        minutes = [25, 50, 25, 75, 50, 25, 0][offset]
        if minutes:
            db.execute(
                "INSERT INTO focus_sessions (date, minutes) VALUES (?, ?)",
                (day.isoformat(), minutes),
            )

    db.execute(
        "UPDATE profile SET name = 'Alex Morgan', course = 'B.Tech Computer Science', "
        "semester = 'Semester 5', daily_hours = 4, target_gpa = 3.8 WHERE id = 1"
    )
    db.commit()
    return jsonify({"message": "Demo data loaded. Explore the dashboard!"})


@app.post("/api/demo/reset")
def reset_demo():
    db = get_db()
    for table in ("timetable", "focus_sessions", "tasks", "events", "topics", "subjects"):
        db.execute(f"DELETE FROM {table}")
    db.commit()
    return jsonify({"message": "All subjects, tasks and plans were cleared."})


# ---------------------------------------------------------------------------
# Friendly JSON errors + start the server
# ---------------------------------------------------------------------------

@app.errorhandler(BadRequest)
def handle_bad_request(error):
    return jsonify({"error": error.description or "Invalid request."}), 400


@app.errorhandler(404)
def handle_404(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    return error


init_db()

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
