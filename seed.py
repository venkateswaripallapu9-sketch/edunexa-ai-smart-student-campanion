"""
Initializes database.db using schema.sql and populates it with demo data
so the app is usable immediately after setup.

Run once: python seed.py
"""
import sqlite3
from werkzeug.security import generate_password_hash
from datetime import date, datetime, timedelta
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "database.db")


def run():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    with open(os.path.join(os.path.dirname(__file__), "schema.sql")) as f:
        conn.executescript(f.read())
    cur = conn.cursor()

    # --- College info ---
    cur.execute(
        "INSERT INTO college_info (name, address, phone, email, website) VALUES (?,?,?,?,?)",
        ("EduNexa Institute of Technology", "123 Knowledge Park, Hyderabad, India",
         "+91-40-12345678", "info@edunexa.edu", "www.edunexa.edu")
    )

    # --- Users: admin, faculty, students ---
    def add_user(username, password, role, name, email):
        cur.execute(
            "INSERT INTO users (username, password, role, name, email) VALUES (?,?,?,?,?)",
            (username, generate_password_hash(password), role, name, email)
        )
        return cur.lastrowid

    admin_id = add_user("admin", "admin123", "admin", "System Administrator", "admin@edunexa.edu")

    fac1_user = add_user("fac_sharma", "faculty123", "faculty", "Dr. Anita Sharma", "sharma@edunexa.edu")
    fac2_user = add_user("fac_rao", "faculty123", "faculty", "Prof. Kiran Rao", "rao@edunexa.edu")

    cur.execute("INSERT INTO faculty (user_id, department) VALUES (?,?)", (fac1_user, "Computer Science"))
    fac1_id = cur.lastrowid
    cur.execute("INSERT INTO faculty (user_id, department) VALUES (?,?)", (fac2_user, "Computer Science"))
    fac2_id = cur.lastrowid

    # --- Subjects ---
    subjects = [
        ("Data Structures", "CS201", "Computer Science"),
        ("Database Systems", "CS202", "Computer Science"),
        ("Operating Systems", "CS203", "Computer Science"),
        ("Computer Networks", "CS204", "Computer Science"),
    ]
    subject_ids = []
    for name, code, dept in subjects:
        cur.execute("INSERT INTO subjects (name, code, department) VALUES (?,?,?)", (name, code, dept))
        subject_ids.append(cur.lastrowid)

    cur.execute("INSERT INTO faculty_subjects (faculty_id, subject_id) VALUES (?,?)", (fac1_id, subject_ids[0]))
    cur.execute("INSERT INTO faculty_subjects (faculty_id, subject_id) VALUES (?,?)", (fac1_id, subject_ids[1]))
    cur.execute("INSERT INTO faculty_subjects (faculty_id, subject_id) VALUES (?,?)", (fac2_id, subject_ids[2]))
    cur.execute("INSERT INTO faculty_subjects (faculty_id, subject_id) VALUES (?,?)", (fac2_id, subject_ids[3]))

    # --- Students ---
    student_data = [
        ("stu_ravi", "student123", "Ravi Kumar", "ravi@edunexa.edu", "CS21001"),
        ("stu_priya", "student123", "Priya Singh", "priya@edunexa.edu", "CS21002"),
        ("stu_amit", "student123", "Amit Patel", "amit@edunexa.edu", "CS21003"),
    ]
    student_ids = []
    for username, pwd, name, email, roll in student_data:
        uid = add_user(username, pwd, "student", name, email)
        cur.execute(
            "INSERT INTO students (user_id, roll_no, class_name, department) VALUES (?,?,?,?)",
            (uid, roll, "3rd Year - Section A", "Computer Science")
        )
        student_ids.append(cur.lastrowid)

    # --- Marks ---
    import random
    random.seed(42)
    for sid in student_ids:
        for subj in subject_ids:
            for exam_type in ("Midterm", "Final"):
                cur.execute(
                    "INSERT INTO marks (student_id, subject_id, exam_type, marks_obtained, max_marks) VALUES (?,?,?,?,?)",
                    (sid, subj, exam_type, random.randint(55, 98), 100)
                )

    # --- Attendance (last 20 days per subject) ---
    today = date.today()
    for sid in student_ids:
        for subj in subject_ids:
            for i in range(20):
                d = today - timedelta(days=i)
                status = "Present" if random.random() > 0.15 else "Absent"
                cur.execute(
                    "INSERT INTO attendance (student_id, subject_id, date, status) VALUES (?,?,?,?)",
                    (sid, subj, d.isoformat(), status)
                )

    # --- Sample exams ---
    cur.execute(
        "INSERT INTO exams (subject_id, faculty_id, title, exam_date, max_marks) VALUES (?,?,?,?,?)",
        (subject_ids[0], fac1_id, "Data Structures - Unit Test 2", (today + timedelta(days=7)).isoformat(), 50)
    )
    cur.execute(
        "INSERT INTO exams (subject_id, faculty_id, title, exam_date, max_marks) VALUES (?,?,?,?,?)",
        (subject_ids[2], fac2_id, "Operating Systems - Final Exam", (today + timedelta(days=21)).isoformat(), 100)
    )

    # --- Sample notifications ---
    cur.execute(
        "INSERT INTO notifications (sender_role, sender_name, title, message, target_role) VALUES (?,?,?,?,?)",
        ("admin", "System Administrator", "Welcome to EduNexa AI",
         "Welcome to the new academic year! Please check your dashboards regularly.", "all")
    )
    cur.execute(
        "INSERT INTO notifications (sender_role, sender_name, title, message, target_role) VALUES (?,?,?,?,?)",
        ("faculty", "Dr. Anita Sharma", "Assignment Reminder",
         "Data Structures assignment 3 is due next Friday.", "student")
    )

    # --- Sample planner tasks ---
    cur.execute(
        "INSERT INTO planner_tasks (student_id, title, description, due_date, completed) VALUES (?,?,?,?,?)",
        (student_ids[0], "Revise Operating Systems Unit 2", "Focus on deadlock and scheduling", (today + timedelta(days=2)).isoformat(), 0)
    )
    cur.execute(
        "INSERT INTO planner_tasks (student_id, title, description, due_date, completed) VALUES (?,?,?,?,?)",
        (student_ids[0], "Submit DBMS lab file", "", (today + timedelta(days=4)).isoformat(), 0)
    )

    # --- Sample online quiz (live right now, for demo purposes) ---
    now = datetime.now()
    quiz_id = cur.execute(
        """INSERT INTO quizzes (subject_id, faculty_id, title, description, start_time, end_time, duration_minutes)
           VALUES (?,?,?,?,?,?,?)""",
        (
            subject_ids[0], fac1_id, "Data Structures - Pop Quiz",
            "Quick 5-question check on arrays, stacks, and linked lists.",
            (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            (now + timedelta(hours=23)).strftime("%Y-%m-%dT%H:%M"),
            15
        )
    ).lastrowid

    quiz_questions = [
        ("Which data structure uses LIFO order?", "Queue", "Stack", "Array", "Linked List", "B", 1),
        ("What is the time complexity of accessing an element in an array by index?",
         "O(n)", "O(log n)", "O(1)", "O(n^2)", "C", 1),
        ("Which structure allows efficient insertion/deletion at both ends?",
         "Array", "Deque", "Stack", "Binary Tree", "B", 1),
        ("In a singly linked list, each node stores a reference to:",
         "The previous node", "The next node", "The head node", "The tail node", "B", 1),
        ("Which operation removes and returns the top element of a stack?",
         "Enqueue", "Dequeue", "Push", "Pop", "D", 1),
    ]
    for q_text, a, b, c, d, correct, marks in quiz_questions:
        cur.execute(
            """INSERT INTO quiz_questions
               (quiz_id, question_text, option_a, option_b, option_c, option_d, correct_option, marks)
               VALUES (?,?,?,?,?,?,?,?)""",
            (quiz_id, q_text, a, b, c, d, correct, marks)
        )

    conn.commit()
    conn.close()
    print("Database initialized at", DB_PATH)
    print("\nDemo logins:")
    print("  Admin    -> username: admin        password: admin123")
    print("  Faculty  -> username: fac_sharma    password: faculty123")
    print("  Faculty  -> username: fac_rao       password: faculty123")
    print("  Student  -> username: stu_ravi      password: student123")
    print("  Student  -> username: stu_priya     password: student123")
    print("  Student  -> username: stu_amit      password: student123")


if __name__ == "__main__":
    run()
