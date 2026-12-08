from flask import Flask, render_template, request, redirect, url_for, session, flash, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from pathlib import Path
import sqlite3
from functools import wraps

app = Flask(__name__)
app.secret_key = "readhub-secret-key-123"

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "readhub.db"
UPLOAD_FOLDER = BASE_DIR / "uploads"
UPLOAD_FOLDER.mkdir(exist_ok=True)
app.config['UPLOAD_FOLDER'] = str(UPLOAD_FOLDER)

# ---------- DATABASE ----------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        email TEXT UNIQUE,
        password TEXT,
        is_admin INTEGER DEFAULT 0
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS books (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        author TEXT,
        category TEXT,
        description TEXT,
        content TEXT,
        pdf_file TEXT,
        link_url TEXT
    )''')
    # Create admin if not exists
    admin = conn.execute("SELECT * FROM users WHERE email=?", ("admin@readhub.com",)).fetchone()
    if not admin:
        conn.execute("INSERT INTO users (name, email, password, is_admin) VALUES (?,?,?,1)",
                     ("Admin", "admin@readhub.com", generate_password_hash("admin123")))
    conn.commit()
    conn.close()

init_db()

# Fix old DB - add link_url column without deleting data
def fix_db():
    try:
        conn = sqlite3.connect('readhub.db')
        cols = [r[1] for r in conn.execute("PRAGMA table_info(books)").fetchall()]
        if 'link_url' not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN link_url TEXT")
            conn.commit()
            print("Added link_url column")
        conn.close()
    except Exception as e:
        print("DB fix:", e)

fix_db()

# ---------- DECORATORS ----------
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash("Please login first.")
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('is_admin'):
            flash("Admin only!")
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

# ---------- PUBLIC PAGES ----------
@app.route('/')
def index():
    conn = get_db()
    books = conn.execute("SELECT * FROM books ORDER BY id DESC LIMIT 6").fetchall()
    conn.close()
    return render_template('index.html', books=books)

@app.route('/books')
def books():
    search = request.args.get('search', '').strip()
    category = request.args.get('category', '').strip()
    conn = get_db()
    if search:
        all_books = conn.execute("SELECT * FROM books WHERE title LIKE ? OR author LIKE ? ORDER BY id DESC",
                                 (f"%{search}%", f"%{search}%")).fetchall()
    elif category:
        all_books = conn.execute("SELECT * FROM books WHERE category=? ORDER BY id DESC", (category,)).fetchall()
    else:
        all_books = conn.execute("SELECT * FROM books ORDER BY id DESC").fetchall()
    categories = conn.execute("SELECT DISTINCT category FROM books").fetchall()
    conn.close()
    return render_template('books.html', books=all_books, categories=categories, search=search)

@app.route('/categories')
def categories():
    conn = get_db()
    cats = conn.execute("SELECT category, COUNT(*) as count FROM books GROUP BY category").fetchall()
    conn.close()
    return render_template('categories.html', categories=cats)

@app.route('/book/<int:book_id>')
def book_detail(book_id):
    conn = get_db()
    book = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    conn.close()
    if not book:
        flash("Book not found.")
        return redirect(url_for('books'))
    return render_template('book_detail.html', book=book)

# ---------- AUTH ----------
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        if not name or not email or not password:
            flash("All fields required.")
            return redirect(url_for('register'))
        conn = get_db()
        existing = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if existing:
            conn.close()
            flash("Email already registered.")
            return redirect(url_for('register'))
        conn.execute("INSERT INTO users (name, email, password, is_admin) VALUES (?,?,?,0)",
                     (name, email, generate_password_hash(password)))
        conn.commit()
        conn.close()
        flash("Registered! Please login.")
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()
        if user and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            session['user_name'] = user['name']
            session['name'] = user['name']
            session['is_admin'] = user['is_admin']
            if user['is_admin']:
                return redirect(url_for('admin'))
            return redirect(url_for('index'))
        flash("Wrong email or password.")
        return redirect(url_for('login'))
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash("Logged out.")
    return redirect(url_for('index'))

# ---------- ADMIN ----------
@app.route('/admin')
@login_required
@admin_required
def admin():
    conn = get_db()
    all_books = conn.execute("SELECT * FROM books ORDER BY id DESC").fetchall()
    all_users = conn.execute("SELECT * FROM users WHERE is_admin = 0").fetchall()
    return render_template('admin.html', books=all_books, users=all_users)

@app.route('/admin/add-book', methods=['POST'])
@login_required
@admin_required
def add_book():
    title = request.form.get('title', '').strip()
    author = request.form.get('author', '').strip()
    category = request.form.get('category', '').strip()
    description = request.form.get('description', '').strip()
    content = request.form.get('content', '').strip()
    link_url = request.form.get('link_url', '').strip()

    if not title or not author or not category:
        flash("Title, author and category are required.")
        return redirect(url_for('admin'))

    # SAVE PDF
    pdf_filename = None
    if 'pdf_file' in request.files:
        file = request.files['pdf_file']
        if file and file.filename != '':
            if file.filename.lower().endswith('.pdf'):
                pdf_filename = secure_filename(file.filename)
                file.save(UPLOAD_FOLDER / pdf_filename)
            else:
                flash("Only PDF files allowed.")
                return redirect(url_for('admin'))

    conn = get_db()
    conn.execute("INSERT INTO books (title, author, category, description, content, pdf_file, link_url) VALUES (?,?,?,?,?,?,?)",
                 (title, author, category, description, content, pdf_filename, link_url))
    conn.commit()
    conn.close()
    flash("Book added successfully!")
    return redirect(url_for('admin'))

@app.route('/admin/edit-book/<int:book_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_book(book_id):
    conn = get_db()
    book = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    if not book:
        conn.close()
        flash("Book not found.")
        return redirect(url_for('admin'))
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        author = request.form.get('author', '').strip()
        category = request.form.get('category', '').strip()
        description = request.form.get('description', '').strip()
        content = request.form.get('content', '').strip()
        link_url = request.form.get('link_url', '').strip()
        pdf_filename = book['pdf_file']
        if 'pdf_file' in request.files:
            file = request.files['pdf_file']
            if file and file.filename != '':
                if file.filename.lower().endswith('.pdf'):
                    pdf_filename = secure_filename(file.filename)
                    file.save(UPLOAD_FOLDER / pdf_filename)
        conn.execute("UPDATE books SET title=?, author=?, category=?, description=?, content=?, pdf_file=?, link_url=?  WHERE id=?",
                     (title, author, category, description, content, pdf_filename, link_url, book_id))
        conn.commit()
        conn.close()
        flash("Book updated!")
        return redirect(url_for('admin'))
    conn.close()
    return render_template('edit_book.html', book=book)

@app.route('/admin/delete-book/<int:book_id>', methods=['POST'])
@login_required
@admin_required
def delete_book(book_id):
    conn = get_db()
    conn.execute("DELETE FROM books WHERE id=?", (book_id,))
    conn.commit()
    conn.close()
    flash("Book deleted!")
    return redirect(url_for('admin'))

# ---------- PDF VIEW / DOWNLOAD ----------
@app.route('/open-link/<int:book_id>')
def open_link(book_id):
    if 'user_id' not in session:
        flash('Please login to open this link')
        return redirect(url_for('login'))
    conn = get_db()
    book = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    conn.close()
    if book and book['link_url']:
        return redirect(book['link_url'])
    flash('No link found for this book')
    return redirect(url_for('books_page'))
@app.route('/view/<filename>')
def view_file(filename):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return send_from_directory(UPLOAD_FOLDER, filename)

@app.route('/download/<filename>')
def download_file(filename):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return send_from_directory(UPLOAD_FOLDER, filename, as_attachment=True)

if __name__ == '__main__':
    app.run(debug=True)