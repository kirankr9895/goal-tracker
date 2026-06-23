from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from functools import wraps
import os
import json

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-change-in-production'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///goals.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# ─── Models ───────────────────────────────────────────────────────────────────

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    goals = db.relationship('Goal', backref='user', lazy=True, cascade='all, delete-orphan')
    xp = db.Column(db.Integer, default=0)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def level(self):
        return self.xp // 100 + 1

    @property
    def level_progress(self):
        return self.xp % 100


class Goal(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    category = db.Column(db.String(50), default='Personal')
    target_value = db.Column(db.Float, default=100)
    current_value = db.Column(db.Float, default=0)
    unit = db.Column(db.String(30), default='%')
    deadline = db.Column(db.Date)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed = db.Column(db.Boolean, default=False)
    completed_at = db.Column(db.DateTime)
    priority = db.Column(db.String(10), default='medium')  # low / medium / high
    milestones = db.relationship('Milestone', backref='goal', lazy=True, cascade='all, delete-orphan')
    logs = db.relationship('ProgressLog', backref='goal', lazy=True, cascade='all, delete-orphan')

    @property
    def progress_pct(self):
        if self.target_value == 0:
            return 100
        return min(round((self.current_value / self.target_value) * 100, 1), 100)

    @property
    def days_left(self):
        if not self.deadline:
            return None
        delta = self.deadline - datetime.utcnow().date()
        return delta.days

    @property
    def status(self):
        if self.completed:
            return 'completed'
        if self.deadline and self.days_left is not None and self.days_left < 0:
            return 'overdue'
        if self.progress_pct >= 75:
            return 'on-track'
        return 'in-progress'


class Milestone(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(db.Integer, db.ForeignKey('goal.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    target_value = db.Column(db.Float)
    achieved = db.Column(db.Boolean, default=False)
    achieved_at = db.Column(db.DateTime)


class ProgressLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(db.Integer, db.ForeignKey('goal.id'), nullable=False)
    value = db.Column(db.Float, nullable=False)
    note = db.Column(db.String(300))
    logged_at = db.Column(db.DateTime, default=datetime.utcnow)


# ─── Auth Helper ──────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


def current_user():
    if 'user_id' in session:
        return User.query.get(session['user_id'])
    return None

# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('landing.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')

        if not username or not email or not password:
            flash('All fields are required.', 'error')
            return render_template('auth.html', mode='register')

        if User.query.filter_by(username=username).first():
            flash('Username already taken.', 'error')
            return render_template('auth.html', mode='register')

        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'error')
            return render_template('auth.html', mode='register')

        user = User(username=username, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        session['user_id'] = user.id
        flash('Welcome! Your account is ready.', 'success')
        return redirect(url_for('dashboard'))

    return render_template('auth.html', mode='register')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            session['user_id'] = user.id
            return redirect(url_for('dashboard'))

        flash('Invalid username or password.', 'error')

    return render_template('auth.html', mode='login')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))


@app.route('/dashboard')
@login_required
def dashboard():
    user = current_user()
    goals = Goal.query.filter_by(user_id=user.id).order_by(Goal.created_at.desc()).all()

    stats = {
        'total': len(goals),
        'completed': sum(1 for g in goals if g.completed),
        'in_progress': sum(1 for g in goals if not g.completed),
        'overdue': sum(1 for g in goals if g.status == 'overdue'),
    }

    # Category breakdown for chart
    cats = {}
    for g in goals:
        cats[g.category] = cats.get(g.category, 0) + 1

    recent_logs = (ProgressLog.query
                   .join(Goal)
                   .filter(Goal.user_id == user.id)
                   .order_by(ProgressLog.logged_at.desc())
                   .limit(5).all())

    return render_template('dashboard.html',
                           user=user, goals=goals, stats=stats,
                           cats=json.dumps(cats), recent_logs=recent_logs)


@app.route('/goals/new', methods=['GET', 'POST'])
@login_required
def new_goal():
    if request.method == 'POST':
        user = current_user()
        deadline_str = request.form.get('deadline')
        deadline = datetime.strptime(deadline_str, '%Y-%m-%d').date() if deadline_str else None

        goal = Goal(
            user_id=user.id,
            title=request.form['title'],
            description=request.form.get('description', ''),
            category=request.form.get('category', 'Personal'),
            target_value=float(request.form.get('target_value', 100)),
            unit=request.form.get('unit', '%'),
            deadline=deadline,
            priority=request.form.get('priority', 'medium'),
        )
        db.session.add(goal)
        db.session.commit()

        # Add milestones
        milestones = request.form.getlist('milestone[]')
        for m in milestones:
            if m.strip():
                db.session.add(Milestone(goal_id=goal.id, title=m.strip()))
        db.session.commit()

        flash('Goal created!', 'success')
        return redirect(url_for('goal_detail', goal_id=goal.id))

    return render_template('goal_form.html', goal=None)


@app.route('/goals/<int:goal_id>')
@login_required
def goal_detail(goal_id):
    user = current_user()
    goal = Goal.query.filter_by(id=goal_id, user_id=user.id).first_or_404()
    logs = ProgressLog.query.filter_by(goal_id=goal_id).order_by(ProgressLog.logged_at.desc()).all()

    # Build chart data
    chart_labels = [l.logged_at.strftime('%b %d') for l in reversed(logs[-10:])]
    chart_values = [l.value for l in reversed(logs[-10:])]

    return render_template('goal_detail.html', goal=goal, logs=logs,
                           chart_labels=json.dumps(chart_labels),
                           chart_values=json.dumps(chart_values))


@app.route('/goals/<int:goal_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_goal(goal_id):
    user = current_user()
    goal = Goal.query.filter_by(id=goal_id, user_id=user.id).first_or_404()

    if request.method == 'POST':
        deadline_str = request.form.get('deadline')
        goal.title = request.form['title']
        goal.description = request.form.get('description', '')
        goal.category = request.form.get('category', 'Personal')
        goal.target_value = float(request.form.get('target_value', 100))
        goal.unit = request.form.get('unit', '%')
        goal.deadline = datetime.strptime(deadline_str, '%Y-%m-%d').date() if deadline_str else None
        goal.priority = request.form.get('priority', 'medium')
        db.session.commit()
        flash('Goal updated.', 'success')
        return redirect(url_for('goal_detail', goal_id=goal.id))

    return render_template('goal_form.html', goal=goal)


@app.route('/goals/<int:goal_id>/delete', methods=['POST'])
@login_required
def delete_goal(goal_id):
    user = current_user()
    goal = Goal.query.filter_by(id=goal_id, user_id=user.id).first_or_404()
    db.session.delete(goal)
    db.session.commit()
    flash('Goal deleted.', 'info')
    return redirect(url_for('dashboard'))


@app.route('/goals/<int:goal_id>/log', methods=['POST'])
@login_required
def log_progress(goal_id):
    user = current_user()
    goal = Goal.query.filter_by(id=goal_id, user_id=user.id).first_or_404()

    value = float(request.form.get('value', 0))
    note = request.form.get('note', '')

    log = ProgressLog(goal_id=goal_id, value=value, note=note)
    db.session.add(log)

    goal.current_value = value

    # Auto-complete if target reached
    if value >= goal.target_value and not goal.completed:
        goal.completed = True
        goal.completed_at = datetime.utcnow()
        user.xp += 50
        flash('🎉 Goal completed! +50 XP earned!', 'success')

    # Check milestones
    for m in goal.milestones:
        if not m.achieved and m.target_value and value >= m.target_value:
            m.achieved = True
            m.achieved_at = datetime.utcnow()
            user.xp += 10
            flash(f'✅ Milestone "{m.title}" achieved! +10 XP', 'success')

    db.session.commit()
    return redirect(url_for('goal_detail', goal_id=goal_id))


@app.route('/goals/<int:goal_id>/milestone', methods=['POST'])
@login_required
def add_milestone(goal_id):
    user = current_user()
    goal = Goal.query.filter_by(id=goal_id, user_id=user.id).first_or_404()
    title = request.form.get('title', '').strip()
    tv = request.form.get('target_value')
    if title:
        m = Milestone(goal_id=goal_id, title=title,
                      target_value=float(tv) if tv else None)
        db.session.add(m)
        db.session.commit()
    return redirect(url_for('goal_detail', goal_id=goal_id))


@app.route('/analytics')
@login_required
def analytics():
    user = current_user()
    goals = Goal.query.filter_by(user_id=user.id).all()

    # Weekly logs for last 4 weeks
    four_weeks_ago = datetime.utcnow() - timedelta(weeks=4)
    logs = (ProgressLog.query
            .join(Goal)
            .filter(Goal.user_id == user.id,
                    ProgressLog.logged_at >= four_weeks_ago)
            .order_by(ProgressLog.logged_at).all())

    # Build weekly data
    weekly = {}
    for log in logs:
        week = log.logged_at.strftime('Week %W')
        weekly[week] = weekly.get(week, 0) + 1

    weekly_labels = list(weekly.keys())
    weekly_counts = list(weekly.values())

    # Category completion rates
    cat_stats = {}
    for g in goals:
        if g.category not in cat_stats:
            cat_stats[g.category] = {'total': 0, 'done': 0}
        cat_stats[g.category]['total'] += 1
        if g.completed:
            cat_stats[g.category]['done'] += 1

    return render_template('analytics.html', user=user, goals=goals,
                           weekly_labels=json.dumps(weekly_labels),
                           weekly_counts=json.dumps(weekly_counts),
                           cat_stats=json.dumps(cat_stats))


@app.route('/profile')
@login_required
def profile():
    user = current_user()
    goals = Goal.query.filter_by(user_id=user.id).all()
    completed = [g for g in goals if g.completed]
    return render_template('profile.html', user=user, goals=goals, completed=completed)


# ─── API for AJAX ─────────────────────────────────────────────────────────────

@app.route('/api/goal/<int:goal_id>/complete', methods=['POST'])
@login_required
def api_toggle_complete(goal_id):
    user = current_user()
    goal = Goal.query.filter_by(id=goal_id, user_id=user.id).first_or_404()
    goal.completed = not goal.completed
    if goal.completed:
        goal.completed_at = datetime.utcnow()
        user.xp += 50
    else:
        goal.completed_at = None
    db.session.commit()
    return jsonify({'completed': goal.completed, 'xp': user.xp})


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=False)