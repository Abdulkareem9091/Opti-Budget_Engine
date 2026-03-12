from flask import Flask, render_template, request, redirect, url_for, session, flash
import os
import sqlite3
import hashlib
import json
import requests
import re
from datetime import datetime

app = Flask(__name__)
app.secret_key = "super_secret_key_change_this"

# ---------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------
CATEGORIES = ['Food', 'Travel', 'Shopping', 'Rent', 'Entertainment', 'Personal Care', 'Income', 'Others']

# Updated AI Configuration
token = os.getenv("HF_TOKEN")
API_URL = "https://router.huggingface.co/v1/chat/completions"
AI_MODEL = "meta-llama/Llama-3.3-70B-Instruct"


# ---------------------------------------------------------
# NEW: Currency Exchange Helper
# ---------------------------------------------------------
def convert_currency(amount, from_curr, to_curr):
    # Standard conversion map for common currencies to satisfy user requirement
    rates = {"USD": 83.0, "EUR": 90.0, "GBP": 105.0, "INR": 1.0, "₹": 1.0, "$": 83.0}
    try:
        # Convert to base (INR) then to target user choice
        base_amt = amount * rates.get(from_curr, 1.0)
        return round(base_amt / rates.get(to_curr, 1.0), 2)
    except:
        return amount


# ---------------------------------------------------------
# Database Initialization
# ---------------------------------------------------------
def init_db():
    with sqlite3.connect("database.db") as conn:
        conn.execute('''
                     CREATE TABLE IF NOT EXISTS users
                     (
                         id
                         INTEGER
                         PRIMARY
                         KEY
                         AUTOINCREMENT,
                         name
                         TEXT,
                         email
                         TEXT
                         UNIQUE
                         NOT
                         NULL,
                         password
                         TEXT
                         NOT
                         NULL,
                         income
                         REAL
                         DEFAULT
                         0
                     )
                     ''')
        conn.execute('''
                     CREATE TABLE IF NOT EXISTS expenses
                     (
                         id
                         INTEGER
                         PRIMARY
                         KEY
                         AUTOINCREMENT,
                         user_id
                         INTEGER
                         NOT
                         NULL,
                         amount
                         REAL
                         NOT
                         NULL,
                         category
                         TEXT
                         NOT
                         NULL,
                         date
                         TEXT
                         NOT
                         NULL,
                         description
                         TEXT,
                         FOREIGN
                         KEY
                     (
                         user_id
                     ) REFERENCES users
                     (
                         id
                     ))
                     ''')
        try:
            conn.execute("ALTER TABLE users ADD COLUMN income REAL DEFAULT 0")
        except:
            pass
        conn.commit()


def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()


# ---------------------------------------------------------
# Updated AI Chatbot API Route (Fixed CRUD & Duplicates)
# ---------------------------------------------------------
@app.route('/api/chat', methods=['POST'])
def chat_api():
    if 'user_id' not in session:
        return {"error": "Unauthorized"}, 401

    user_id = session['user_id']
    user_currency = session.get('currency', '₹')
    data = request.json
    user_message = data.get('message', '')
    context_content = data.get('context', "")
    today = datetime.now().strftime("%Y-%m-%d")

    # Fetch LIVE database state to prevent "Stuck Context"
    with sqlite3.connect("database.db") as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, date, description, category, amount FROM expenses WHERE user_id=? ORDER BY date DESC LIMIT 15",
            (user_id,))
        live_db_data = cur.fetchall()

    history_context = "\n".join([f"ID:{row[0]} | {row[1]} | {row[2]} | {row[3]} | {row[4]}" for row in live_db_data])

    system_instructions = f"""
    Today: {today}. User Base Currency: {user_currency}.
    ACTIVE DATABASE RECORDS:
    {history_context}

    NEW UPLOADED TEXT:
    {context_content}

    STRICT RULES:
    1. To ADD: AUTO_ADD: {{"amount": 10.0, "orig_currency": "USD", "category": "Food", "date": "{today}", "description": "text"}}
    2. To DELETE: AUTO_DELETE: {{"id": 123}}
    3. To UPDATE: AUTO_UPDATE: {{"id": 123, "amount": 50.0}}
    4. To DELETE ALL: AUTO_DELETE_ALL: {{"confirm": "true"}}
    5. CURRENCY: If a receipt is in a different currency, specify it in 'orig_currency'.
    6. DUPES: If 'NEW UPLOADED TEXT' matches an 'ACTIVE DATABASE RECORD', DO NOT issue an AUTO_ADD.
    """

    payload = {"model": AI_MODEL, "messages": [{"role": "system", "content": system_instructions},
                                               {"role": "user", "content": user_message}], "temperature": 0.1}

    try:
        response = requests.post(API_URL, headers={"Authorization": f"Bearer {HF_TOKEN}"}, json=payload)
        bot_content = response.json()['choices'][0]['message']['content']
        clear_context = False

        with sqlite3.connect("database.db") as conn:
            # Handle ADD with Currency Conversion
            adds = re.findall(r'AUTO_ADD:\s*(\{.*?\})', bot_content, re.DOTALL)
            for item in adds:
                ex = json.loads(item)
                final_amt = convert_currency(ex['amount'], ex.get('orig_currency', user_currency), user_currency)
                conn.execute("INSERT INTO expenses (user_id, amount, category, date, description) VALUES (?,?,?,?,?)",
                             (user_id, final_amt, ex['category'], ex['date'], ex['description']))
                clear_context = True

            # Handle CRUD Operations
            if "AUTO_DELETE_ALL" in bot_content:
                conn.execute("DELETE FROM expenses WHERE user_id=?", (user_id,))

            deletes = re.findall(r'AUTO_DELETE:\s*(\{.*?\})', bot_content, re.DOTALL)
            for item in deletes:
                conn.execute("DELETE FROM expenses WHERE id=? AND user_id=?", (json.loads(item)['id'], user_id))

            updates = re.findall(r'AUTO_UPDATE:\s*(\{.*?\})', bot_content, re.DOTALL)
            for item in updates:
                ex = json.loads(item)
                conn.execute("UPDATE expenses SET amount=COALESCE(?, amount) WHERE id=? AND user_id=?",
                             (ex.get('amount'), ex['id'], user_id))

            conn.commit()

        return {"choices": [{"message": {"content": bot_content}}], "clear_context": clear_context}
    except Exception as e:
        return {"error": str(e)}, 500


# ---------------------------------------------------------
# Core Routes (Untouched logic)
# ---------------------------------------------------------
@app.route('/')
def home(): return render_template('home.html')


@app.route('/set_currency', methods=['POST'])
def set_currency():
    session['currency'] = request.json.get('currency', '₹')
    return {"status": "success"}


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email, password = request.form['email'], hash_password(request.form['password'])
        with sqlite3.connect("database.db") as conn:
            user = conn.execute("SELECT id, name FROM users WHERE email=? AND password=?", (email, password)).fetchone()
            if user:
                session['user_id'], session['user_name'] = user[0], user[1] or email.split('@')[0]
                return redirect(url_for('dashboard'))
        flash("Invalid credentials.", "error")
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name, email, password = request.form.get('name', ''), request.form['email'], hash_password(
            request.form['password'])
        with sqlite3.connect("database.db") as conn:
            try:
                conn.execute("INSERT INTO users (name, email, password, income) VALUES (?, ?, ?, 0)",
                             (name, email, password))
                conn.commit()
                return redirect(url_for('login'))
            except sqlite3.IntegrityError:
                flash("Email exists!", "error")
    return render_template('register.html')


@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']
    with sqlite3.connect("database.db") as conn:
        cur = conn.cursor()
        total_spend = \
        cur.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE user_id = ? AND category != 'Income'",
                    (user_id,)).fetchone()[0]
        transaction_income = \
        cur.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE user_id = ? AND category = 'Income'",
                    (user_id,)).fetchone()[0]
        base_income = (cur.execute("SELECT income FROM users WHERE id = ?", (user_id,)).fetchone() or [0])[0]
        balance = (transaction_income + base_income) - total_spend
        current_month = datetime.now().strftime('%Y-%m')
        this_month_spend = cur.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE user_id = ? AND category != 'Income' AND substr(date, 1, 7) = ?",
            (user_id, current_month)).fetchone()[0]
        all_expenses = cur.execute(
            "SELECT id, date, description, category, amount FROM expenses WHERE user_id = ? ORDER BY date DESC",
            (user_id,)).fetchall()
        cat_data = cur.execute(
            "SELECT category, SUM(amount) FROM expenses WHERE user_id = ? AND category != 'Income' GROUP BY category",
            (user_id,)).fetchall()
        month_data = cur.execute(
            "SELECT substr(date, 1, 7), SUM(amount) FROM expenses WHERE user_id = ? AND category != 'Income' GROUP BY 1 ORDER BY 1",
            (user_id,)).fetchall()

    return render_template('dashboard.html', username=session.get('user_name', 'User'), total_spend=total_spend,
                           balance=balance,
                           this_month_spend=this_month_spend, categories=[r[0] for r in cat_data],
                           amounts=[float(r[1]) for r in cat_data],
                           months=[r[0] for r in month_data], monthly_amounts=[float(r[1]) for r in month_data],
                           recent_transactions=all_expenses[:5], all_expenses=all_expenses,
                           currency=session.get('currency', '₹'))


@app.route('/expenses')
def expenses():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id, cat_filter, month_filter = session['user_id'], request.args.get('category'), request.args.get('month')
    query = "SELECT id, date, description, category, amount FROM expenses WHERE user_id = ?"
    params = [user_id]
    if cat_filter: query += " AND category = ?"; params.append(cat_filter)
    if month_filter: query += " AND date LIKE ?"; params.append(f"{month_filter}%")
    with sqlite3.connect("database.db") as conn:
        all_exp = conn.execute(query + " ORDER BY date DESC", tuple(params)).fetchall()
    return render_template('expenses.html', expenses=all_exp, categories=CATEGORIES, sel_cat=cat_filter,
                           sel_month=month_filter)


@app.route('/delete_all', methods=['POST'])
def delete_all_expenses():
    if 'user_id' not in session: return redirect(url_for('login'))
    with sqlite3.connect("database.db") as conn:
        conn.execute("DELETE FROM expenses WHERE user_id = ?", (session['user_id'],))
    flash("All records cleared.")
    return redirect(url_for('expenses'))


@app.route('/add-expense', methods=['GET', 'POST'])
def add_expense():
    if 'user_id' not in session: return redirect(url_for('login'))
    if request.method == 'POST':
        with sqlite3.connect("database.db") as conn:
            conn.execute("INSERT INTO expenses (user_id, amount, category, date, description) VALUES (?, ?, ?, ?, ?)",
                         (session['user_id'], float(request.form['amount']), request.form['category'],
                          request.form['date'], request.form.get('description', '')))
        return redirect(url_for('dashboard'))
    return render_template('add_expense.html', categories=CATEGORIES)


@app.route('/edit/<int:id>', methods=['GET', 'POST'])
def edit_expense(id):
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']
    with sqlite3.connect("database.db") as conn:
        if request.method == 'POST':
            conn.execute("UPDATE expenses SET amount=?, category=?, date=?, description=? WHERE id=? AND user_id=?",
                         (float(request.form['amount']), request.form['category'], request.form['date'],
                          request.form.get('description', ''), id, user_id))
            return redirect(url_for('expenses'))
        expense = conn.execute("SELECT amount, category, date, description FROM expenses WHERE id=? AND user_id=?",
                               (id, user_id)).fetchone()
    return render_template('edit_expense.html', expense=expense, categories=CATEGORIES)


@app.route('/delete/<int:id>')
def delete_expense(id):
    if 'user_id' not in session: return redirect(url_for('login'))
    with sqlite3.connect("database.db") as conn:
        conn.execute("DELETE FROM expenses WHERE id=? AND user_id=?", (id, session['user_id']))
    return redirect(url_for('expenses'))


@app.route('/chatbot')
def chatbot():
    if 'user_id' not in session: return redirect(url_for('login'))
    return render_template('chatbot.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('home'))


if __name__ == '__main__':
    init_db()
    app.run(debug=True)