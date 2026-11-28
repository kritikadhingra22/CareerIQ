from flask import Flask, render_template, request, redirect, session, flash
import mysql.connector
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import timedelta
import os
from dotenv import load_dotenv
from flask import make_response, send_file
from io import BytesIO
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.lib import colors
from reportlab.lib.units import inch
from xml.sax.saxutils import escape
import re
from pypdf import PdfReader

# Load environment variables
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

app = Flask(__name__)

app.permanent_session_lifetime = timedelta(days=365)
app.secret_key = os.getenv("SECRET_KEY")

print("DB Password Loaded:", bool(os.getenv("DB_PASSWORD")))

# MySQL Database Connection
db = mysql.connector.connect(
    host=os.getenv("DB_HOST"),
    port=int(os.getenv("DB_PORT", 4000)),
    user=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    database=os.getenv("DB_NAME"),
    ssl_ca=os.getenv("DB_SSL_CA"),
    ssl_verify_cert=True,
    ssl_verify_identity=True
)

print("MySQL Database Connected Successfully!")


# ============================================================
# DATABASE CONNECTION AUTO-RECONNECT
# ============================================================

@app.before_request
def reconnect_database():
    global db

    try:
        db.ping(reconnect=True, attempts=3, delay=2)

    except mysql.connector.Error:
        db = mysql.connector.connect(
            host=os.getenv("DB_HOST"),
            port=int(os.getenv("DB_PORT", 4000)),
            user=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD"),
            database=os.getenv("DB_NAME"),
            ssl_ca=os.getenv("DB_SSL_CA"),
            ssl_verify_cert=True,
            ssl_verify_identity=True
        )


# ============================================================
# HOME
# ============================================================

@app.route("/")
def home():
    return render_template("index.html")


# ============================================================
# LOGIN
# ============================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        cursor = db.cursor(dictionary=True)

        try:
            cursor.execute(
                "SELECT id, name, email, password_hash FROM users WHERE email = %s",
                (email,)
            )

            user = cursor.fetchone()

            if user and check_password_hash(user["password_hash"], password):

                session.permanent = True

                session["user_id"] = user["id"]
                session["user_email"] = user["email"]
                session["user_name"] = user["name"]

                cursor.execute(
                    "SELECT id FROM students WHERE email = %s LIMIT 1",
                    (email,)
                )

                existing_profile = cursor.fetchone()

                if existing_profile:
                    return redirect("/dashboard")

                else:
                    return redirect("/profile")

            flash("Invalid email or password. Please try again.")
            return redirect("/login")

        except mysql.connector.Error:

            flash("Unable to log in right now. Please try again.")
            return redirect("/login")

        finally:
            cursor.close()

    return render_template("login.html")


# ============================================================
# REGISTRATION
# ============================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not name or not email or not password or not confirm_password:

            flash("Please fill in all required fields.")
            return redirect("/register")

        if len(password) < 8:

            flash("Password must be at least 8 characters long.")
            return redirect("/register")

        if password != confirm_password:

            flash("Passwords do not match.")
            return redirect("/register")

        cursor = db.cursor(dictionary=True)

        try:
            cursor.execute(
                "SELECT id FROM users WHERE email = %s",
                (email,)
            )

            existing_user = cursor.fetchone()

            if existing_user:

                flash("An account with this email already exists. Please log in.")
                return redirect("/login")

            password_hash = generate_password_hash(password)

            cursor.execute(
                """
                INSERT INTO users (name, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (name, email, password_hash)
            )

            new_user_id = cursor.lastrowid

            db.commit()

            session.permanent = True

            session["user_id"] = new_user_id
            session["user_email"] = email
            session["user_name"] = name

            flash("Account created successfully! Please complete your profile.")

            return redirect("/profile")

        except mysql.connector.Error:

            db.rollback()

            flash("Unable to create account. Please try again.")
            return redirect("/register")

        finally:
            cursor.close()

    return render_template("register.html")


# ============================================================
# STUDENT DASHBOARD
# ============================================================


@app.route("/dashboard")
def dashboard():

    if "user_email" not in session:
        return redirect("/login")


    cursor = db.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT name, email, college, degree, academic_year,
                   graduation_year, cgpa, skills, interests,
                   certifications, projects, career_goal, desired_career
            FROM students
            WHERE email = %s
            LIMIT 1
        """, (session["user_email"],))

        student = cursor.fetchone()

        profile_completion = 0
        skills_assessed = 0
        placement_activities = 0

        if student:

            # Calculate profile completion
            core_fields = [
                "name",
                "email",
                "college",
                "degree",
                "academic_year",
                "graduation_year",
                "skills",
                "interests"
            ]

            completed_fields = sum(
                1 for field in core_fields
                if student.get(field) not in (None, "")
            )

            profile_completion = round(
                (completed_fields / len(core_fields)) * 100
            )

            # Count actual skills of the logged-in student
            if student.get("skills"):
                skills_assessed = len([
                    skill.strip()
                    for skill in student["skills"].split(",")
                    if skill.strip()
                ])

            # Count actual placement activities of this student
            cursor.execute("""
                SELECT COUNT(*) AS total
                FROM student_activity_logs
                WHERE user_email = %s
                AND activity_type IN (
                    'placement_readiness',
                    'resume_analysis',
                    'interview_practice'
                )
            """, (session["user_email"],))

            activity_record = cursor.fetchone()

            if activity_record:
                placement_activities = activity_record["total"]

        return render_template(
            "dashboard.html",
            profile_completion=profile_completion,
            student=student,
            skills_assessed=skills_assessed,
            placement_activities=placement_activities
        )

    finally:
        cursor.close()



# ============================================================
# STUDENT ANALYTICS
# ============================================================

@app.route("/analytics")
def analytics():

    if "user_email" not in session:
        return redirect("/login")

    cursor = db.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT name, email, college, degree, academic_year,
                   graduation_year, skills, interests,
                   certifications, projects, career_goal,
                   desired_career
            FROM students
            WHERE email = %s
            LIMIT 1
        """, (session["user_email"],))

        student = cursor.fetchone()

    finally:
        cursor.close()

    core_fields = [
        "name",
        "email",
        "college",
        "degree",
        "academic_year",
        "graduation_year",
        "skills",
        "interests"
    ]

    if student:

        completed_fields = sum(
            1 for field in core_fields
            if student.get(field) not in (None, "")
        )

        profile_completion = round(
            (completed_fields / len(core_fields)) * 100
        )

        skill_count = len([
            s for s in (student.get("skills") or "").split(",")
            if s.strip()
        ])

        project_count = len([
            p for p in (student.get("projects") or "").split(",")
            if p.strip()
        ])

        certification_count = len([
            c for c in (student.get("certifications") or "").split(",")
            if c.strip()
        ])

    else:

        profile_completion = 0
        skill_count = 0
        project_count = 0
        certification_count = 0

    return render_template(
        "analytics.html",
        student=student,
        profile_completion=profile_completion,
        skill_count=skill_count,
        project_count=project_count,
        certification_count=certification_count
    )


# ============================================================
# MODULE 3 - PLACEMENT READINESS PREDICTION
# ============================================================

@app.route("/readiness")
def readiness():

    # Login check
    if "user_email" not in session:
        return redirect("/login")

    cursor = db.cursor(dictionary=True)

    try:
        # Fetch only the logged-in student's information
        cursor.execute("""
            SELECT name, cgpa, skills, projects, certifications,
                   academic_year, desired_career
            FROM students
            WHERE email = %s
            LIMIT 1
        """, (session["user_email"],))

        student = cursor.fetchone()

    finally:
        cursor.close()

    # Default values
    readiness_score = 0

    skills_score = 0
    projects_score = 0
    certifications_score = 0
    career_score = 0

    if student:

        # Technical Skills - 40 marks
        if student.get("skills"):

            skills = student["skills"].strip()

            skill_count = len(
                [s for s in skills.split(",") if s.strip()]
            )

            skills_score = min(skill_count * 5, 40)

        # Projects - 30 marks
        if student.get("projects"):

            projects = student["projects"].strip()

            project_count = len(
                [p for p in projects.split(",") if p.strip()]
            )

            projects_score = min(project_count * 15, 30)

        # Certifications - 20 marks
        if student.get("certifications"):

            certifications = student["certifications"].strip()

            certification_count = len(
                [c for c in certifications.split(",") if c.strip()]
            )

            certifications_score = min(
                certification_count * 10, 20
            )

        # Career Direction - 10 marks
        if student.get("desired_career"):

            career_score = 10

    # Total Readiness Score
    readiness_score = round(
        skills_score
        + projects_score
        + certifications_score
        + career_score
    )

    # Readiness Level
    if readiness_score >= 80:

        readiness_level = "Excellent"

    elif readiness_score >= 60:

        readiness_level = "Good"

    elif readiness_score >= 40:

        readiness_level = "Moderate"

    else:

        readiness_level = "Needs Improvement"


    

    return render_template(
        "readiness.html",
        student=student,
        readiness_score=readiness_score,
        readiness_level=readiness_level,
        skills_score=skills_score,
        projects_score=projects_score,
        certifications_score=certifications_score,
        career_score=career_score
    )


# ============================================================
# MODULE 4 - AI CAREER RECOMMENDATION
# ============================================================

@app.route("/career-recommendation")
def career_recommendation():

    # Login check
    if "user_email" not in session:
        return redirect("/login")

    cursor = db.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT name, degree, academic_year, cgpa,
                   skills, interests, certifications,
                   projects, career_goal, desired_career
            FROM students
            WHERE email = %s
            LIMIT 1
        """, (session["user_email"],))

        student = cursor.fetchone()

    finally:
        cursor.close()

    # No student profile
    if not student:
        return render_template(
            "career_recommendation.html",
            student=None,
            recommendations=[],
            no_profile=True
        )

    # ========================================================
    # CAREER PROFILES AND REQUIRED SKILLS
    # ========================================================

    career_profiles = {

        "Data Analyst": {
            "skills": [
                "python", "sql", "excel", "statistics",
                "pandas", "numpy", "data visualization",
                "power bi", "tableau"
            ],
            "interests": [
                "data", "analytics", "analysis",
                "numbers", "statistics", "business"
            ]
        },

        "Data Scientist": {
            "skills": [
                "python", "statistics", "sql", "numpy",
                "pandas", "data visualization",
                "machine learning", "scikit-learn"
            ],
            "interests": [
                "data", "analytics", "statistics",
                "machine learning", "research", "mathematics"
            ]
        },

        "AI/ML Engineer": {
            "skills": [
                "python", "mathematics", "statistics",
                "numpy", "pandas", "machine learning",
                "scikit-learn", "deep learning",
                "tensorflow", "pytorch"
            ],
            "interests": [
                "artificial intelligence", "ai",
                "machine learning", "deep learning",
                "robotics", "technology"
            ]
        },

        "Software Developer": {
            "skills": [
                "programming fundamentals", "python",
                "java", "c++", "c", "javascript",
                "data structures", "algorithms",
                "git", "database", "problem solving"
            ],
            "interests": [
                "programming", "software", "technology",
                "problem solving", "applications", "coding"
            ]
        },

        "Web Developer": {
            "skills": [
                "html", "css", "javascript", "react",
                "node.js", "database", "git",
                "python", "flask", "php"
            ],
            "interests": [
                "web", "website", "design",
                "frontend", "backend", "technology"
            ]
        },

        "Cyber Security Analyst": {
            "skills": [
                "networking", "linux", "python",
                "cyber security fundamentals",
                "cryptography", "wireshark",
                "ethical hacking", "penetration testing"
            ],
            "interests": [
                "cyber security", "cybersecurity",
                "security", "ethical hacking",
                "networking", "privacy", "technology"
            ]
        },

        "Cloud & DevOps Engineer": {
            "skills": [
                "linux", "networking", "git",
                "cloud computing", "aws", "docker",
                "jenkins", "kubernetes"
            ],
            "interests": [
                "cloud", "cloud computing", "aws",
                "devops", "infrastructure",
                "technology", "automation"
            ]
        },

        "Database Administrator / Data Engineer": {
            "skills": [
                "sql", "mysql", "database management",
                "python", "postgresql", "pandas",
                "etl", "data engineering"
            ],
            "interests": [
                "database", "data", "data engineering",
                "sql", "analytics", "technology"
            ]
        }
    }

    # ========================================================
    # CAREER-SPECIFIC ORDERED LEARNING ROADMAPS
    # ========================================================

    learning_roadmaps = {

        "Data Analyst": [
            "Python",
            "SQL",
            "Excel",
            "Statistics",
            "Pandas",
            "NumPy",
            "Data Visualization",
            "Power BI",
            "Tableau"
        ],

        "Data Scientist": [
            "Python",
            "Statistics",
            "SQL",
            "NumPy",
            "Pandas",
            "Data Visualization",
            "Machine Learning",
            "Scikit-learn"
        ],

        "AI/ML Engineer": [
            "Python",
            "Mathematics",
            "Statistics",
            "NumPy",
            "Pandas",
            "Machine Learning",
            "Scikit-learn",
            "Deep Learning",
            "TensorFlow",
            "PyTorch"
        ],

        "Software Developer": [
            "Programming Fundamentals",
            "Python",
            "Java",
            "C",
            "C++",
            "JavaScript",
            "Data Structures",
            "Algorithms",
            "Git",
            "Database",
            "Problem Solving"
        ],

        "Web Developer": [
            "HTML",
            "CSS",
            "JavaScript",
            "React",
            "Node.js",
            "Database",
            "Git"
        ],

        "Cyber Security Analyst": [
            "Networking",
            "Linux",
            "Python",
            "Cyber Security Fundamentals",
            "Cryptography",
            "Wireshark",
            "Ethical Hacking",
            "Penetration Testing"
        ],

        "Cloud & DevOps Engineer": [
            "Linux",
            "Networking",
            "Git",
            "Cloud Computing",
            "AWS",
            "Docker",
            "Jenkins",
            "Kubernetes"
        ],

        "Database Administrator / Data Engineer": [
            "SQL",
            "MySQL",
            "Database Management",
            "Python",
            "PostgreSQL",
            "Pandas",
            "ETL",
            "Data Engineering"
        ]
    }

    recommendations = []

    # ========================================================
    # PREPARE STUDENT SKILLS
    # ========================================================

    student_skills = {
        skill.strip().lower()
        for skill in (student.get("skills") or "").split(",")
        if skill.strip()
    }

    # ========================================================
    # PREPARE STUDENT INTERESTS
    # ========================================================

    student_interest_text = (
        student.get("interests") or ""
    ).strip().lower()

    student_interests = {
        interest.strip().lower()
        for interest in student_interest_text.split(",")
        if interest.strip()
    }

    # No skills and no interests
    if not student_skills and not student_interests:
        return render_template(
            "career_recommendation.html",
            student=student,
            recommendations=[],
            no_profile=False
        )

    # ========================================================
    # CALCULATE CAREER MATCH
    # ========================================================

    for career, profile in career_profiles.items():

        career_skills = set(profile["skills"])
        career_interests = set(profile["interests"])

        # Matching skills
        matching_skills = (
            student_skills.intersection(career_skills)
        )

        # Missing skills
        missing_skills = (
            career_skills - student_skills
        )

        # Flexible interest matching
        matching_interests = {
            interest
            for interest in career_interests
            if interest in student_interest_text
            or any(
                interest in student_interest
                or student_interest in interest
                for student_interest in student_interests
            )
        }

        # Skill match percentage
        skill_score = (
            len(matching_skills) / len(career_skills) * 100
            if career_skills else 0
        )

        # Interest match percentage
        interest_score = (
            len(matching_interests) / len(career_interests) * 100
            if career_interests else 0
        )

        # Recommendation status
        if student_skills and student_interests:

            match_score = round(
                (skill_score * 0.60) +
                (interest_score * 0.40)
            )

            status = "Skill and Interest Match"

        elif student_interests:

            match_score = None
            status = "Interest-Based Suggestion"

        else:

            match_score = round(skill_score)
            status = "Skill-Based Match"

        # ====================================================
        # FIND NEXT SKILLS USING LEARNING ORDER
        # ====================================================

        roadmap = learning_roadmaps.get(career, [])

        ordered_missing_skills = [
            skill
            for skill in roadmap
            if skill.lower() not in student_skills
        ]

        recommendations.append({

            "career": career,

            "score": match_score,

            "status": status,

            "matching_skills": sorted(matching_skills),

            "missing_skills": sorted(missing_skills)[:5],

            "matching_interests": sorted(matching_interests),

            "skill_score": round(skill_score),

            "interest_score": round(interest_score),

            "priority_skills": ordered_missing_skills[:5]

        })

    # ========================================================
    # SORT CAREER RECOMMENDATIONS
    # ========================================================

    recommendations.sort(
        key=lambda x: (
            x["score"] if x["score"] is not None else -1,
            x["interest_score"],
            len(x["matching_interests"]),
            len(x["matching_skills"])
        ),
        reverse=True
    )

    # ========================================================
    # SEND DATA TO HTML
    # ========================================================

    return render_template(
        "career_recommendation.html",
        student=student,
        recommendations=recommendations,
        no_profile=False
    )


# ============================================================
# LOGOUT
# ============================================================

@app.route("/logout")
def logout():

    session.clear()

    return redirect("/login")


# ============================================================
# STUDENT PROFILE MANAGEMENT
# ============================================================

@app.route("/profile", methods=["GET", "POST"])
def profile():

    if "user_email" not in session:
        return redirect("/login")

    email = session["user_email"]

    cursor = db.cursor(dictionary=True)

    try:

        if request.method == "POST":

            name = request.form.get("name", "").strip()
            college = request.form.get("college", "").strip() or None
            degree = request.form.get("degree", "").strip() or None
            academic_year = request.form.get("academic_year", "").strip() or None
            graduation_year = request.form.get("graduation_year", "").strip() or None
            cgpa = request.form.get("cgpa", "").strip() or None
            skills = request.form.get("skills", "").strip() or None
            interests = request.form.get("interests", "").strip() or None
            certifications = request.form.get("certifications", "").strip() or None
            projects = request.form.get("projects", "").strip() or None
            career_goal = request.form.get("career_goal") or None
            desired_career = request.form.get("desired_career", "").strip() or None

            cursor.execute(
                "SELECT id FROM students WHERE email = %s LIMIT 1",
                (email,)
            )

            existing = cursor.fetchone()

            if existing:

                cursor.execute("""
                    UPDATE students
                    SET name=%s, college=%s, degree=%s,
                        academic_year=%s, graduation_year=%s, cgpa=%s,
                        skills=%s, interests=%s, certifications=%s,
                        projects=%s, career_goal=%s, desired_career=%s
                    WHERE id=%s
                """, (
                    name, college, degree,
                    academic_year, graduation_year, cgpa,
                    skills, interests, certifications,
                    projects, career_goal, desired_career,
                    existing["id"]
                ))

            else:

                cursor.execute("""
                    INSERT INTO students (
                        name, email, college, degree, academic_year,
                        graduation_year, cgpa, skills, interests,
                        certifications, projects, career_goal, desired_career
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    name, email, college, degree,
                    academic_year, graduation_year, cgpa,
                    skills, interests, certifications,
                    projects, career_goal, desired_career
                ))

            db.commit()

            flash("Profile saved successfully!")

            return redirect("/dashboard")

        cursor.execute(
            "SELECT * FROM students WHERE email = %s LIMIT 1",
            (email,)
        )

        student = cursor.fetchone()

        return render_template("profile.html", student=student)

    except mysql.connector.Error:

        db.rollback()

        flash("Unable to save or load your profile. Please try again.")

        return redirect("/dashboard")

    finally:
        cursor.close()


# ============================================================
# VIEW STUDENT PROFILE
# ============================================================

@app.route("/view-profile")
def view_profile():

    if "user_email" not in session:
        return redirect("/login")

    cursor = db.cursor(dictionary=True)

    try:

        cursor.execute(
            "SELECT * FROM students WHERE email = %s LIMIT 1",
            (session["user_email"],)
        )

        student = cursor.fetchone()

        if not student:

            flash("Please complete your profile first.")

            return redirect("/profile")

        return render_template("view_profile.html", student=student)

    finally:
        cursor.close()


# ============================================================
# MODULE 5 - RESUME INTELLIGENCE (INTERFACE)
# ============================================================

@app.route("/resume-intelligence")
def resume_intelligence():

    if "user_email" not in session:
        return redirect("/login")

    return render_template("resume_intelligence.html")


# ============================================================
# MODULE 5 - RESUME BUILDER
# ============================================================

@app.route("/resume-builder", methods=["GET", "POST"])
def resume_builder():

    if "user_email" not in session:
        return redirect("/login")

    cursor = db.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT name, email, college, degree, academic_year,
                   graduation_year, skills, certifications, projects
            FROM students
            WHERE email = %s
            LIMIT 1
        """, (session["user_email"],))

        student = cursor.fetchone()

    finally:
        cursor.close()

    if not student:
        flash("Please complete your student profile first.")
        return redirect("/profile")

    if request.method == "POST":

        resume_data = {
            "name": request.form.get("name", "").strip(),
            "email": request.form.get("email", "").strip(),
            "phone": request.form.get("phone", "").strip(),
            "location": request.form.get("location", "").strip(),
            "summary": request.form.get("summary", "").strip(),
            "professional_title": request.form.get("professional_title", "").strip(),
            "soft_skills": request.form.get("soft_skills", "").strip(),
            "achievements": request.form.get("achievements", "").strip(),
            "degree": request.form.get("degree", "").strip(),
            "college": request.form.get("college", "").strip(),
            "graduation_year": request.form.get("graduation_year", "").strip(),
            "skills": request.form.get("skills", "").strip(),
            "projects": request.form.get("projects", "").strip(),
            "certifications": request.form.get("certifications", "").strip(),
            "linkedin": request.form.get("linkedin", "").strip(),
            "github": request.form.get("github", "").strip()
        }

        if not resume_data["name"] or not resume_data["email"]:
            flash("Name and email are required.")
            return render_template(
                "resume_builder.html",
                resume=resume_data
            )
        
        # SAVE RESUME DETAILS IN DATABASE

       
        cursor = db.cursor()

        cursor.execute("""
            INSERT INTO resume_details (
                user_email, name, email, phone, location,
                summary, professional_title, degree, college,
                graduation_year, skills, soft_skills, projects,
                certifications, achievements, linkedin, github
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s
            )
            ON DUPLICATE KEY UPDATE
                name = VALUES(name),
                email = VALUES(email),
                phone = VALUES(phone),
                location = VALUES(location),
                summary = VALUES(summary),
                professional_title = VALUES(professional_title),
                degree = VALUES(degree),
                college = VALUES(college),
                graduation_year = VALUES(graduation_year),
                skills = VALUES(skills),
                soft_skills = VALUES(soft_skills),
                projects = VALUES(projects),
                certifications = VALUES(certifications),
                achievements = VALUES(achievements),
                linkedin = VALUES(linkedin),
                github = VALUES(github)
        """, (
            session["user_email"],
            resume_data["name"],
            resume_data["email"],
            resume_data["phone"],
            resume_data["location"],
            resume_data["summary"],
            resume_data["professional_title"],
            resume_data["degree"],
            resume_data["college"],
            resume_data["graduation_year"],
            resume_data["skills"],
            resume_data["soft_skills"],
            resume_data["projects"],
            resume_data["certifications"],
            resume_data["achievements"],
            resume_data["linkedin"],
            resume_data["github"]
        ))

        db.commit()
        cursor.close()



        
        # ====================================================
        # CAREERIQ - PROFESSIONAL RESUME PDF GENERATOR
        # ====================================================

        pdf_buffer = BytesIO()

        document = SimpleDocTemplate(
            pdf_buffer,
            pagesize=A4,
            rightMargin=48,
            leftMargin=48,
            topMargin=42,
            bottomMargin=42,
            title="Professional Resume",
            author="CareerIQ"
        )

        styles = getSampleStyleSheet()

        name_style = ParagraphStyle(
            "ResumeName",
            parent=styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=25,
            leading=30,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#17365D"),
            spaceAfter=7
        )

        title_style = ParagraphStyle(
            "ProfessionalTitle",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=11,
            leading=16,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#167A9B"),
            spaceAfter=10
        )

        contact_style = ParagraphStyle(
            "ContactDetails",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=15,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#536579"),
            spaceAfter=15
        )

        heading_style = ParagraphStyle(
            "SectionHeading",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11.5,
            leading=16,
            textColor=colors.HexColor("#167A9B"),
            spaceBefore=16,
            spaceAfter=7,
            keepWithNext=True
        )

        body_style = ParagraphStyle(
            "ResumeBody",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=10,
            leading=15,
            textColor=colors.HexColor("#263445"),
            spaceAfter=7
        )

        bullet_style = ParagraphStyle(
            "ResumeBullet",
            parent=body_style,
            leftIndent=14,
            firstLineIndent=-9,
            spaceAfter=7
        )
        story = []

        # HEADER

        story.append(
            Paragraph(
                escape(resume_data["name"]),
                name_style
            )
        )

        if resume_data.get("professional_title"):
            story.append(
                Paragraph(
                    escape(resume_data["professional_title"]),
                    title_style
                )
            )

        contact_items = [
            resume_data.get("email", ""),
            resume_data.get("phone", ""),
            resume_data.get("location", "")
        ]

        contact_text = " | ".join(
            escape(item) for item in contact_items if item
        )

        if resume_data.get("linkedin"):
            contact_text += (
                " | LinkedIn: " +
                escape(resume_data["linkedin"])
            )

        if resume_data.get("github"):
            contact_text += (
                " | GitHub: " +
                escape(resume_data["github"])
            )

        if contact_text:
            story.append(
                Paragraph(contact_text, contact_style)
            )

        story.append(
            HRFlowable(
                width="100%",
                thickness=1.5,
                color=colors.HexColor("#167A9B"),
                spaceBefore=2,
                spaceAfter=8
            )
        )

        # SECTION HELPER

        def add_section(title, content, bullet=False):

            content = (content or "").strip()

            if not content:
                return

            story.append(
                Paragraph(
                    escape(title.upper()),
                    heading_style
                )
            )

            story.append(
                HRFlowable(
                    width="100%",
                    thickness=0.5,
                    color=colors.HexColor("#CBD5E1"),
                    spaceAfter=7
                )
            )

            if bullet:

                items = [
                    item.strip().lstrip("•- ").strip()
                    for item in content.splitlines()
                    if item.strip()
                ]

                for item in items:
                    story.append(
                        Paragraph(
                            "&bull; " + escape(item),
                            bullet_style
                        )
                    )

            else:

                formatted = escape(content).replace(
                    "\n", "<br/>"
                )

                story.append(
                    Paragraph(formatted, body_style)
                )

            
        # PROJECTS SECTION - PROFESSIONAL FORMATTING

        project_title_style = ParagraphStyle(
            "ProjectTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=15,
            textColor=colors.HexColor("#167A9B"),
            spaceBefore=5,
            spaceAfter=5
        )

        project_detail_style = ParagraphStyle(
            "ProjectDetail",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=14,
            leftIndent=10,
            textColor=colors.HexColor("#263445"),
            spaceAfter=4
        )

        def add_projects_section(content):

            content = (content or "").strip()

            if not content:
                return

            story.append(
                Paragraph("PROJECTS", heading_style)
            )

            story.append(
                HRFlowable(
                    width="100%",
                    thickness=0.5,
                    color=colors.HexColor("#CBD5E1"),
                    spaceAfter=9
                )
            )

            # Separate projects using blank lines
            project_blocks = re.split(
                r"\n\s*\n",
                content
            )

            for index, block in enumerate(project_blocks):

                lines = [
                    line.strip()
                    for line in block.splitlines()
                    if line.strip()
                ]

                project_name = ""
                description = ""
                technologies = []
                other_details = []

                for line in lines:

                    if line.lower().startswith("project:"):
                        project_name = line.split(":", 1)[1].strip()

                    elif line.lower().startswith("description:"):
                        description = line.split(":", 1)[1].strip()

                    elif line.lower().startswith("technologies:"):
                        technologies.append(
                            line.split(":", 1)[1].strip()
                        )

                    else:
                        other_details.append(line)

                # Project name
                if project_name:
                    story.append(
                        Paragraph(
                            "Project: <b>" + escape(project_name) + "</b>",
                            project_title_style
                        )
                    )

                # Description
                if description:
                    story.append(
                        Paragraph(
                            "<b>Description:</b> " + escape(description),
                            project_detail_style
                        )
                    )

                # Technologies
                for technology in technologies:
                    if technology:
                        story.append(
                            Paragraph(
                                "<b>Technologies:</b> " + escape(technology),
                                project_detail_style
                            )
                        )

                # Preserve any additional project details
                for detail in other_details:
                    story.append(
                        Paragraph(
                            escape(detail),
                            project_detail_style
                        )
                    )

                # Space and separator between projects
                if index < len(project_blocks) - 1:

                    story.append(
                        Spacer(1, 5)
                    )

                    story.append(
                        HRFlowable(
                            width="100%",
                            thickness=0.4,
                            color=colors.HexColor("#D9E2EC"),
                            spaceBefore=3,
                            spaceAfter=7
                        )
                    )


        # PROFESSIONAL SUMMARY

        add_section(
            "Professional Summary",
            resume_data.get("summary", "")
        )

        # EDUCATION

        education_items = []

        if resume_data.get("degree"):
            education_items.append(resume_data["degree"])

        if resume_data.get("college"):
            education_items.append(resume_data["college"])

        if resume_data.get("graduation_year"):
            education_items.append(
                "Graduation Year: " +
                resume_data["graduation_year"]
            )

        add_section(
            "Education",
            "\n".join(education_items)
        )

        # HARD SKILLS

        skills = resume_data.get("skills", "").strip()

        if skills:
            skill_items = [
                item.strip()
                for item in skills.replace("\n", ",").split(",")
                if item.strip()
            ]

            add_section(
                "Technical Skills",
                " | ".join(skill_items)
            )

        # SOFT SKILLS

        soft_skills = resume_data.get(
            "soft_skills", ""
        ).strip()

        if soft_skills:
            soft_items = [
                item.strip()
                for item in soft_skills.replace("\n", ",").split(",")
                if item.strip()
            ]

            add_section(
                "Soft Skills",
                " | ".join(soft_items)
            )
        # PROJECTS

        add_projects_section(
            resume_data.get("projects", "")
        )

        # CERTIFICATIONS

        add_section(
            "Certifications",
            resume_data.get("certifications", ""),
            bullet=True
        )

        # ACHIEVEMENTS

        add_section(
            "Achievements",
            resume_data.get("achievements", ""),
            bullet=True
        )

        # BUILD PDF

        document.build(story)

        pdf_buffer.seek(0)

        # SAFE PERSONALIZED FILENAME

        safe_name = re.sub(
            r"[^a-zA-Z0-9_-]",
            "_",
            resume_data["name"].strip()
        )

        safe_name = re.sub(
            r"_+",
            "_",
            safe_name
        ).strip("_")

        if not safe_name:
            safe_name = "Student"

        return send_file(
            pdf_buffer,
            as_attachment=True,
            download_name=f"{safe_name}_Resume.pdf",
            mimetype="application/pdf"
        )




    resume = {
        "name": student.get("name") or "",
        "email": student.get("email") or "",
        "professional_title": "",
        "phone": "",
        "location": "",
        "summary": "",
        "degree": student.get("degree") or "",
        "college": student.get("college") or "",
        "graduation_year": student.get("graduation_year") or "",
        "skills": student.get("skills") or "",
        "soft_skills": "",
        "projects": student.get("projects") or "",
        "certifications": student.get("certifications") or "",
        "achievements": "",
        "linkedin": "",
        "github": ""
    }


    # LOAD PREVIOUSLY SAVED RESUME DETAILS

    cursor = db.cursor(dictionary=True)

    cursor.execute("""
        SELECT * FROM resume_details
        WHERE user_email = %s
    """, (session["user_email"],))

    saved_resume = cursor.fetchone()
    cursor.close()

    if saved_resume:
        resume.update(saved_resume)


    return render_template(
        "resume_builder.html",
        resume=resume
    )


# ============================================================
# MODULE 5 - RESUME ANALYZER
# ============================================================

@app.route("/resume-analyzer", methods=["GET", "POST"])
def resume_analyzer():

    if "user_email" not in session:
        return redirect("/login")

    result = None
    error = None

    if request.method == "POST":

        uploaded_file = request.files.get("resume_file")

        if not uploaded_file or uploaded_file.filename == "":
            error = "Please select a PDF resume to upload."

        elif not uploaded_file.filename.lower().endswith(".pdf"):
            error = "Only PDF files are supported."

        else:
            try:
                pdf_data = uploaded_file.read()

                if not pdf_data:
                    error = "The uploaded file is empty."

                elif len(pdf_data) > 5 * 1024 * 1024:
                    error = "File size must be less than 5 MB."

                elif not pdf_data.startswith(b"%PDF-"):
                    error = "Invalid PDF file. Please upload a valid PDF."

                else:
                    pdf_reader = PdfReader(BytesIO(pdf_data))

                    if pdf_reader.is_encrypted:
                        error = "Password-protected PDFs are not supported."

                    elif len(pdf_reader.pages) > 10:
                        error = "Please upload a PDF with a maximum of 10 pages."

                    else:
                        resume_text = ""

                        for page in pdf_reader.pages:
                            resume_text += (page.extract_text() or "") + "\n"

                        resume_text = resume_text.strip()
                        text_lower = resume_text.lower()

                        if len(resume_text) < 50:
                            error = (
                                "No readable text found. "
                                "This may be a scanned PDF. "
                                "Please upload a text-based PDF."
                            )

                        else:
                            checks = [
                                {
                                    "name": "Contact Information",
                                    "found": bool(re.search(
                                        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                                        resume_text
                                    )),
                                    "suggestion": "Add a professional email address and contact number."
                                },
                                {
                                    "name": "Professional Summary",
                                    "found": any(word in text_lower for word in [
                                        "summary", "objective", "profile"
                                    ]),
                                    "suggestion": "Add a short professional summary or career objective."
                                },
                                {
                                    "name": "Education",
                                    "found": any(word in text_lower for word in [
                                        "education", "qualification", "degree", "university", "college"
                                    ]),
                                    "suggestion": "Include your degree, college and graduation year."
                                },
                                {
                                    "name": "Technical Skills",
                                    "found": any(word in text_lower for word in [
                                        "skills", "technical skills", "programming"
                                    ]),
                                    "suggestion": "Add a separate section listing your technical skills."
                                },
                                {
                                    "name": "Projects",
                                    "found": "project" in text_lower,
                                    "suggestion": "Include academic or personal projects with brief descriptions."
                                },
                                {
                                    "name": "Certifications",
                                    "found": any(word in text_lower for word in [
                                        "certification", "certifications", "certificate"
                                    ]),
                                    "suggestion": "Add relevant courses and certifications, if available."
                                },
                                {
                                    "name": "Achievements",
                                    "found": any(word in text_lower for word in [
                                        "achievement", "achievements", "awards", "accomplishments"
                                    ]),
                                    "suggestion": "Highlight relevant achievements, awards or accomplishments."
                                },
                                {
                                    "name": "Professional Links",
                                    "found": any(word in text_lower for word in [
                                        "linkedin.com", "github.com"
                                    ]),
                                    "suggestion": "Add your LinkedIn or GitHub profile link, if available."
                                }
                            ]

                            found_count = sum(
                                1 for item in checks if item["found"]
                            )

                            score = round(
                                (found_count / len(checks)) * 100
                            )

                            result = {
                                "score": score,
                                "found_count": found_count,
                                "total_count": len(checks),
                                "checks": checks,
                                "suggestions": [
                                    item["suggestion"]
                                    for item in checks
                                    if not item["found"]
                                ]
                            }



                            # Save successful resume analysis activity
                            activity_cursor = db.cursor()

                            try:
                                activity_cursor.execute("""
                                    INSERT INTO student_activity_logs
                                    (user_email, activity_type, skill_count)
                                    VALUES (%s, %s, %s)
                                """, (
                                    session["user_email"],
                                    "resume_analysis",
                                    0
                                ))

                                db.commit()

                            finally:
                                activity_cursor.close()


            except Exception:
                error = (
                    "Unable to read this PDF. "
                    "Please upload a valid, readable PDF resume."
                )

    return render_template(
        "resume_analyzer.html",
        result=result,
        error=error
    )


# ============================================================
# MODULE 6 - AI INTERVIEW PREPARATION
# ============================================================

@app.route("/interview-preparation", methods=["GET", "POST"])
def interview_preparation():

    if "user_email" not in session:
        return redirect("/login")

    question_bank = {

        "Data Analyst": [
            {
                "question": "What is Data Analysis?",
                "answer": "Data Analysis is the process of collecting, cleaning, organizing and analyzing data to find useful information, identify patterns and support better decision-making.",
                "keywords": ["collecting", "cleaning", "analyzing", "patterns", "decision"],
                "points": ["Data collection", "Data cleaning", "Finding patterns", "Decision-making"],
                "explanation": "A Data Analyst works with raw data and converts it into meaningful insights."
            },
            {
                "question": "What is the difference between SQL and Excel?",
                "answer": "SQL is used to store, retrieve and manage data in relational databases. Excel is a spreadsheet application used for calculations, data organization, analysis and visualization.",
                "keywords": ["database", "query", "spreadsheet", "calculations", "data"],
                "points": ["SQL manages database records", "Excel uses spreadsheets", "SQL retrieves data using queries"],
                "explanation": "Both tools are useful for data analysis, but they serve different purposes."
            }
        ],

        "Data Scientist": [
            {
                "question": "What is Data Science?",
                "answer": "Data Science is a field that uses statistics, programming, mathematics and machine learning to analyze data and discover useful patterns for solving problems.",
                "keywords": ["statistics", "programming", "data", "machine learning", "patterns"],
                "points": ["Statistics", "Programming", "Machine Learning", "Data analysis"],
                "explanation": "Data Science combines multiple techniques to extract knowledge from data."
            },
            {
                "question": "What is the difference between Data Science and Data Analysis?",
                "answer": "Data Analysis mainly focuses on examining existing data to find insights. Data Science is broader and also involves building predictive models using statistics and machine learning.",
                "keywords": ["insights", "predictive", "models", "machine learning", "data"],
                "points": ["Data Analysis finds insights", "Data Science builds predictive models", "Machine Learning is often used"],
                "explanation": "Data Analysis is one part of the broader field of Data Science."
            }
        ],

        "AI/ML Engineer": [
            {
                "question": "What is Machine Learning?",
                "answer": "Machine Learning is a branch of Artificial Intelligence that allows computers to learn patterns from data and make predictions or decisions without being explicitly programmed for every task.",
                "keywords": ["artificial intelligence", "learn", "patterns", "data", "predictions"],
                "points": ["Branch of AI", "Learns from data", "Finds patterns", "Makes predictions"],
                "explanation": "Machine Learning systems improve their performance by learning from examples."
            },
            {
                "question": "What is supervised learning?",
                "answer": "Supervised learning is a type of machine learning in which a model is trained using labelled data. The model learns the relationship between input data and known outputs to predict results for new data.",
                "keywords": ["labelled", "data", "model", "input", "output", "predict"],
                "points": ["Uses labelled data", "Learns input-output relationships", "Predicts new results"],
                "explanation": "Examples include email spam detection and house price prediction."
            }
        ],

        "Software Developer": [
            {
                "question": "What is the software development life cycle?",
                "answer": "The Software Development Life Cycle, or SDLC, is a structured process used to develop software. Its main stages include planning, requirement analysis, design, development, testing, deployment and maintenance.",
                "keywords": ["planning", "requirements", "design", "development", "testing", "deployment"],
                "points": ["Planning", "Requirement analysis", "Design", "Development", "Testing", "Maintenance"],
                "explanation": "SDLC helps teams develop reliable software in an organized manner."
            },
            {
                "question": "What is object-oriented programming?",
                "answer": "Object-oriented programming is a programming approach based on classes and objects. Its main concepts include encapsulation, inheritance, polymorphism and abstraction.",
                "keywords": ["classes", "objects", "encapsulation", "inheritance", "polymorphism", "abstraction"],
                "points": ["Classes and objects", "Encapsulation", "Inheritance", "Polymorphism", "Abstraction"],
                "explanation": "OOP helps organize code into reusable and manageable components."
            }
        ],

        "Web Developer": [
            {
                "question": "What is the difference between HTML, CSS and JavaScript?",
                "answer": "HTML provides the structure of a webpage, CSS controls its appearance and styling, and JavaScript adds interactivity and dynamic functionality.",
                "keywords": ["structure", "styling", "appearance", "interactivity", "functionality"],
                "points": ["HTML creates structure", "CSS handles design", "JavaScript adds interactivity"],
                "explanation": "These three technologies work together to build interactive websites."
            },
            {
                "question": "What is the difference between frontend and backend development?",
                "answer": "Frontend development focuses on the user interface and the parts of a website users interact with. Backend development handles server-side operations, application logic and database communication.",
                "keywords": ["user interface", "frontend", "server", "backend", "database"],
                "points": ["Frontend handles user interface", "Backend handles server logic", "Backend communicates with databases"],
                "explanation": "Both frontend and backend work together to create a complete web application."
            }
        ],

        "Cyber Security Analyst": [
            {
                "question": "What is Cyber Security?",
                "answer": "Cyber Security is the practice of protecting computers, networks, applications and data from unauthorized access, cyberattacks and damage.",
                "keywords": ["protecting", "computers", "networks", "data", "unauthorized", "attacks"],
                "points": ["Protects systems", "Secures networks", "Protects data", "Prevents cyberattacks"],
                "explanation": "Cyber Security helps maintain the confidentiality, integrity and availability of information."
            },
            {
                "question": "What is phishing?",
                "answer": "Phishing is a cyberattack in which attackers use fake emails, messages or websites to trick people into sharing sensitive information such as passwords and banking details.",
                "keywords": ["attack", "fake", "emails", "passwords", "information", "sensitive"],
                "points": ["A social engineering attack", "Uses fake messages or websites", "Steals sensitive information"],
                "explanation": "Checking suspicious links and verifying senders can help prevent phishing."
            }
        ],

        "Cloud & DevOps Engineer": [
            {
                "question": "What is Cloud Computing?",
                "answer": "Cloud Computing provides computing services such as storage, servers, databases and software over the internet instead of requiring users to maintain all infrastructure locally.",
                "keywords": ["internet", "storage", "servers", "services", "infrastructure"],
                "points": ["Provides services over the internet", "Offers storage and servers", "Reduces local infrastructure requirements"],
                "explanation": "Cloud computing allows organizations to access computing resources when required."
            },
            {
                "question": "What is DevOps?",
                "answer": "DevOps is a combination of development and operations practices that improves collaboration between software development and IT operations teams. It uses automation and continuous integration and delivery to release software faster.",
                "keywords": ["development", "operations", "collaboration", "automation", "continuous integration", "delivery"],
                "points": ["Development and operations", "Team collaboration", "Automation", "Continuous integration and delivery"],
                "explanation": "DevOps helps teams build, test and release software more efficiently."
            }
        ],

        "Database Administrator / Data Engineer": [
            {
                "question": "What is a DBMS?",
                "answer": "A Database Management System is software used to create, store, organize, retrieve and manage data in databases. Examples include MySQL, Oracle and PostgreSQL.",
                "keywords": ["database", "store", "organize", "retrieve", "manage", "data"],
                "points": ["Stores data", "Organizes records", "Retrieves information", "Manages databases"],
                "explanation": "A DBMS provides an organized way to manage and access information."
            },
            {
                "question": "What is database normalization?",
                "answer": "Database normalization is the process of organizing data into related tables to reduce data redundancy and improve data consistency. Common normal forms include 1NF, 2NF and 3NF.",
                "keywords": ["organizing", "tables", "redundancy", "consistency", "1nf", "2nf", "3nf"],
                "points": ["Organizes data into tables", "Reduces redundancy", "Improves consistency", "Uses normal forms"],
                "explanation": "Normalization helps maintain accurate and well-organized database records."
            }
        ]
    }

   
    hr_questions = [
        {
            "question": "Tell me about yourself.",
            "answer": """Good morning! My name is [Your Name], and I am currently pursuing a Bachelor of Technology in [Your Branch] from [Your College].

I have a strong interest in technology and software development. During my academic journey, I have developed skills in [Mention Your Technical Skills, such as Python, SQL, Java or Web Development].

I have also worked on academic and personal projects that helped me understand how theoretical concepts can be applied to real-world problems. One of my projects involved [Briefly Explain Your Project and Your Contribution].

Apart from technical skills, I consider myself a quick learner, responsible and willing to take on new challenges. I enjoy learning new technologies and improving my problem-solving abilities.

As a fresher, I am looking for an opportunity where I can apply my knowledge, learn from experienced professionals and contribute positively to the organization. Thank you.""",
            "points": [
                "Start with your name and educational background",
                "Mention relevant technical skills",
                "Explain one academic or personal project",
                "Highlight your strengths",
                "Explain your career objective"
            ],
            "explanation": "This is a professional fresher introduction. Personalize the placeholders with your actual education, skills and project experience. Keep your introduction natural and around 60 to 90 seconds."
        },

        {
            "question": "What are your strengths and weaknesses?",
            "answer": """I believe my main strengths are my willingness to learn, problem-solving ability and adaptability. I enjoy understanding new concepts and applying them through practical work. I am also responsible towards my tasks and try to complete them within the given time.

One area I am currently improving is my confidence when communicating in unfamiliar professional situations. I am working on this by practising presentations, participating in discussions and explaining my technical work more clearly.

I believe identifying weaknesses and taking consistent steps to improve them is an important part of professional growth.""",
            "points": [
                "Mention two or three genuine strengths",
                "Support strengths with practical examples",
                "Choose a genuine but manageable weakness",
                "Explain the steps you are taking to improve"
            ],
            "explanation": "Recruiters want self-awareness. Avoid saying that you have no weaknesses or mentioning a weakness without explaining how you are improving."
        },

        {
            "question": "Why should we hire you?",
            "answer": """As a fresher, I may not have extensive professional experience, but I have a strong willingness to learn and develop my skills.

I have built a foundation in computer science and have been working on improving my technical knowledge through programming, academic projects and practical learning.

I am adaptable, responsible and open to feedback. I understand that starting a professional career involves continuous learning, teamwork and dedication.

I believe my learning attitude, technical foundation and commitment to improvement will allow me to contribute to your team while growing as a professional.""",
            "points": [
                "Explain your relevant technical foundation",
                "Mention practical learning or projects",
                "Highlight adaptability and teamwork",
                "Show willingness to learn",
                "Connect your qualities with the job role"
            ],
            "explanation": "A fresher should focus on potential, relevant skills, practical learning and attitude rather than claiming extensive experience."
        },

        {
            "question": "Where do you see yourself in five years?",
            "answer": """In the next five years, I see myself as a skilled and confident professional in my chosen field.

I want to strengthen my technical knowledge, gain practical industry experience and work on challenging projects. I also want to improve my communication, teamwork and problem-solving abilities.

As I gain experience, I would like to take greater responsibilities, contribute to important projects and become someone the organization can depend on.

My main goal is continuous professional growth while creating value for the organization.""",
            "points": [
                "Show realistic career goals",
                "Mention technical and professional growth",
                "Explain your willingness to take responsibility",
                "Connect your growth with organizational contribution"
            ],
            "explanation": "Recruiters look for ambition, commitment and realistic expectations. Avoid focusing only on salary or job titles."
        },

        {
            "question": "Why do you want to join our company?",
            "answer": """I want to join your organization because I see it as an opportunity to begin my professional journey in a learning-oriented environment.

I am interested in understanding how technology is used to solve real-world business problems. Working with experienced professionals would help me improve my technical and professional abilities.

I would also like to contribute through my existing knowledge, willingness to learn and dedication towards assigned responsibilities.

I believe this opportunity can help me grow professionally while allowing me to make a meaningful contribution to the organization.""",
            "points": [
                "Research the company's work and services",
                "Mention what interests you about the organization",
                "Explain what you hope to learn",
                "Explain how you can contribute"
            ],
            "explanation": "Before an actual interview, customize this answer using genuine information about the company and the specific job role."
        }
    ]


    selected_role = request.values.get(
        "role", "Data Analyst"
    )

    question_type = request.values.get(
        "question_type", "Technical"
    )

    mode = request.values.get("mode", "learn")

    try:
        question_index = int(
            request.values.get("question_index", 0)
        )
    except (ValueError, TypeError):
        question_index = 0

    if selected_role not in question_bank:
        selected_role = "Data Analyst"

    if question_type not in ["Technical", "HR"]:
        question_type = "Technical"

    if mode not in ["learn", "practice"]:
        mode = "learn"

    question_list = (
        question_bank[selected_role]
        if question_type == "Technical"
        else hr_questions
    )

    feedback = None
    score = None
    answer = ""
    show_model_answer = (mode == "learn")

    if "next_question" in request.form:
        question_index += 1

    question_index = question_index % len(question_list)

    question_data = question_list[question_index]

    
    if "submit_answer" in request.form:

        answer = request.form.get("answer", "").strip()

        if answer:

            answer_lower = answer.lower()
            word_count = len(answer.split())

            if question_type == "Technical":

                # Check technical keywords
                keywords = question_data["keywords"]

                matched = [
                    word for word in keywords
                    if word.lower() in answer_lower
                ]

                missing = [
                    word for word in keywords
                    if word.lower() not in answer_lower
                ]

                keyword_score = round(
                    (len(matched) / max(len(keywords), 1)) * 60
                )

                # Check answer length
                if word_count >= 40:
                    length_score = 20
                elif word_count >= 25:
                    length_score = 15
                elif word_count >= 12:
                    length_score = 8
                else:
                    length_score = 0

                # Check practical example
                example_phrases = [
                    "for example",
                    "for instance",
                    "such as",
                    "e.g.",
                    "real-world"
                ]

                example_score = 20 if any(
                    phrase in answer_lower
                    for phrase in example_phrases
                ) else 0

                score = min(
                    keyword_score + length_score + example_score,
                    100
                )

                if missing:
                    feedback = (
                        f"You covered {len(matched)} out of "
                        f"{len(keywords)} important concepts. "
                        f"Try including: {', '.join(missing[:4])}."
                    )
                else:
                    feedback = (
                        "You covered all important technical concepts. "
                        "Try to explain them clearly with practical examples."
                    )

            else:

                # HR answer evaluation
                hr_focus_terms = {
                    0: ["education", "skills", "project", "college", "learning", "career"],
                    1: ["strength", "weakness", "improve", "learning", "adaptability", "problem"],
                    2: ["skills", "project", "team", "learning", "contribute", "responsible"],
                    3: ["goal", "growth", "experience", "skills", "responsibility", "career"],
                    4: ["company", "organization", "learning", "contribute", "technology", "opportunity"]
                }

                focus_terms = hr_focus_terms.get(question_index, [])

                matched_terms = [
                    term for term in focus_terms
                    if term in answer_lower
                ]

                missing_terms = [
                    term for term in focus_terms
                    if term not in answer_lower
                ]

                # Answer completeness
                if word_count >= 60:
                    length_score = 40
                elif word_count >= 40:
                    length_score = 30
                elif word_count >= 25:
                    length_score = 20
                elif word_count >= 10:
                    length_score = 10
                else:
                    length_score = 0

                # Relevance
                relevance_score = round(
                    (len(matched_terms) / max(len(focus_terms), 1)) * 40
                )

                # Supporting details
                detail_phrases = [
                    "for example",
                    "for instance",
                    "such as",
                    "because",
                    "my project",
                    "i learned",
                    "i worked"
                ]

                detail_score = 20 if any(
                    phrase in answer_lower
                    for phrase in detail_phrases
                ) else 0

                score = min(
                    length_score + relevance_score + detail_score,
                    100
                )

                if missing_terms:
                    feedback = (
                        "Try adding more relevant details about: "
                        + ", ".join(missing_terms[:3]) + "."
                    )
                else:
                    feedback = (
                        "Your answer covers the main relevant points. "
                        "Keep it natural and include genuine examples."
                    )

            # Final performance feedback
            if score >= 80:
                feedback = "Excellent attempt! " + feedback
            elif score >= 60:
                feedback = "Good attempt! " + feedback
            elif score >= 40:
                feedback = "Fair attempt. " + feedback
            else:
                feedback = "Needs improvement. " + feedback


            # Save completed interview practice activity
            activity_cursor = db.cursor()

            try:
                activity_cursor.execute("""
                    INSERT INTO student_activity_logs
                    (user_email, activity_type, skill_count)
                    VALUES (%s, %s, %s)
                """, (
                    session["user_email"],
                    "interview_practice",
                    0
                ))

                db.commit()

            finally:
                activity_cursor.close()


            show_model_answer = True

        else:
            feedback = "Please write an answer before submitting."


    return render_template(
        "interview_preparation.html",
        roles=question_bank.keys(),
        selected_role=selected_role,
        question_type=question_type,
        question_index=question_index,
        question=question_data["question"],
        mode=mode,
        model_answer=question_data["answer"],
        key_points=question_data["points"],
        explanation=question_data["explanation"],
        show_model_answer=show_model_answer,
        feedback=feedback,
        score=score,
        answer=answer
    )


# ============================================================
# RUN APPLICATION
# ============================================================

if __name__ == "__main__":
    app.run(debug=True)
