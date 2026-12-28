"""Excel/CSV user import used by directors (users page) and teachers (Sinfim).

The uploaded file may contain ready-made logins and passwords.  Every row is
imported in its own savepoint: one bad row is reported and skipped, the rest
still land in the database exactly where they belong (school, class,
subjects).  Missing/weak passwords are replaced with a strong auto-generated
one and flagged in the result list.
"""
import csv
import io
import re

from django.conf import settings as dj_settings
from django.contrib.auth.password_validation import get_password_validators, validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction

from apps.accounts.models import User
from apps.accounts.rbac import roles_for_actor
from apps.accounts.services import generate_temporary_password, make_unique_username
from apps.schools.models import ClassGroup, Enrollment, Subject, TeacherAssignment

ROLE_ALIASES = {
    'direktor': 'school_admin', 'director': 'school_admin', 'maktab_admini': 'school_admin',
    'admin': 'school_admin', 'school_admin': 'school_admin', 'boshqaruvchi': 'school_admin',
    'ustoz': 'teacher', 'teacher': 'teacher', 'oqituvchi': 'teacher', 'murabbiy': 'teacher',
    'oquvchi': 'student', 'student': 'student', "o'quvchi": 'student', 'talaba': 'student',
    'ota-ona': 'parent', 'parent': 'parent', 'valideyn': 'parent',
    'moderator': 'moderator', 'finance_admin': 'finance_admin', 'moliya': 'finance_admin',
    'support_agent': 'support_agent', 'support': 'support_agent', 'yordam': 'support_agent',
    'superadmin': 'superadmin',
}

HEADER_ALIASES = {
    'first_name': ('firstname', 'ism', 'name', 'first', 'nom', 'имя'),
    'last_name': ('lastname', 'familiya', 'family', 'last', 'surname', 'фамилия'),
    'username': ('username', 'login', 'user', 'foydalanuvchi', 'логин', 'nickname'),
    'password': ('password', 'parol', 'pass', 'пароль', 'password1'),
    'email': ('email', 'mail', 'e-mail', 'pochta', 'почта'),
    'role': ('role', 'rol', 'роль', 'type', 'turi', 'vazifa'),
    'class_name': ('class', 'classname', 'class_name', 'classgroup', 'sinf', 'sin nomi', 'sinf nomi', 'klass', 'класс', 'guruh'),
    'subjects': ('subject', 'subjects', 'fan', 'fanlar', 'предмет', 'fan nomi'),
    'phone': ('phone', 'telefon', 'tel', 'телефон'),
    'telegram_chat_id': ('telegram', 'telegramchatid', 'telegram_chat_id', 'tg', 'chatid'),
}


def _norm_header(value):
    text = str(value or '').strip().lower()
    text = text.replace("‘", "'").replace('`', "'").replace('’', "'")
    return re.sub(r'[\s_\-]+', '', text)


def normalize_role(value, default='student'):
    raw = str(value or '').strip().lower().replace('‘', "'")
    raw_compact = raw.replace(' ', '')
    for key, role in ROLE_ALIASES.items():
        if raw == key or raw_compact == key.replace(' ', '').replace('-', ''):
            return role
    # role display names from the platform, e.g. "School admin / Direktor"
    for choice_value, label in User.Role.choices:
        if raw == label.lower() or raw == choice_value:
            return choice_value
    return default


def parse_user_rows(uploaded):
    """Return (rows, errors) with normalized keys (see HEADER_ALIASES)."""
    errors = []
    rows = []
    try:
        if uploaded.name.lower().endswith(('.xlsx', '.xlsm')):
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(uploaded.read()), read_only=True, data_only=True)
            raw = list(workbook.active.iter_rows(values_only=True))
            if not raw:
                return [], ['Fayl bo‘sh.']
            headers = [_norm_header(v) for v in raw[0]]
            data = [dict(zip(headers, row)) for row in raw[1:]]
        elif uploaded.name.lower().endswith('.csv'):
            text = uploaded.read().decode('utf-8-sig')
            reader = csv.reader(io.StringIO(text))
            all_rows = list(reader)
            if not all_rows:
                return [], ['Fayl bo‘sh.']
            headers = [_norm_header(v) for v in all_rows[0]]
            data = [dict(zip(headers, row)) for row in all_rows[1:]]
        else:
            return [], ['Faqat .xlsx yoki .csv fayl qabul qilinadi.']
    except Exception as exc:
        return [], [f'Faylni o‘qib bo‘lmadi: {exc}']

    def pick(row, field):
        for alias in HEADER_ALIASES[field]:
            key = _norm_header(alias)
            value = row.get(key)
            if value not in (None, ''):
                return str(value).strip()
        return ''

    for index, row in enumerate(data, start=2):
        first = pick(row, 'first_name')
        last = pick(row, 'last_name')
        if not first and not last:
            continue  # blank trailing lines are ignored silently
        if not first:
            errors.append(f'{index}-qatorda ism bo‘sh — qator o‘tkazildi.')
            continue
        subjects_raw = pick(row, 'subjects')
        subjects = [s.strip() for s in re.split(r'[;,/]', subjects_raw) if s.strip()] if subjects_raw else []
        rows.append({
            'row': index,
            'first_name': first, 'last_name': last,
            'username': pick(row, 'username'),
            'password': pick(row, 'password'),
            'email': pick(row, 'email'),
            'role_raw': pick(row, 'role'),
            'class_name': pick(row, 'class_name'),
            'subjects': subjects,
            'phone': pick(row, 'phone'),
            'telegram_chat_id': pick(row, 'telegram_chat_id'),
        })
    return rows, errors


def _find_class(school, class_name):
    if not class_name or school is None:
        return None
    qs = ClassGroup.objects.filter(school=school, is_archived=False)
    found = qs.filter(name__iexact=class_name).first()
    if found:
        return found
    # "9" or "9-sinf" -> first class of that grade
    match = re.search(r'\d+', class_name)
    if match and class_name.strip().lower() in (match.group(), f"{match.group()}-sinf", f"{match.group()} sinf"):
        return qs.filter(grade=int(match.group())).order_by('name').first()
    return None


def import_user_rows(rows, *, school, actor=None, default_role='student',
                     fixed_class=None, fixed_role=None, default_password=''):
    """Import normalized rows. Returns (created, messages).

    created: list of (user, password, generated_flag)
    messages: list[str] — per-row notes/errors (import continues regardless).
    """
    created = []
    messages = []
    allowed_roles = roles_for_actor(actor) if actor is not None and not fixed_role else None
    for row in rows:
        index = row.get('row', '?')
        try:
            with transaction.atomic():
                role = fixed_role or normalize_role(row.get('role_raw'), default=default_role)
                if fixed_role is None and allowed_roles is not None and role not in allowed_roles:
                    messages.append(f'{index}-qator: rol "{role}" sizga ruxsat etilmagan — qator o‘tkazildi.')
                    continue
                if role == 'superadmin':
                    messages.append(f'{index}-qator: superadmin rolini import qilib bo‘lmaydi.')
                    continue
                username = (row.get('username') or '').strip() or make_unique_username(
                    row['first_name'], row['last_name'])
                if User.objects.filter(username__iexact=username).exists():
                    messages.append(f'{index}-qator: login "{username}" band — qator o‘tkazildi.')
                    continue
                raw_password = (row.get('password') or '').strip() or (default_password or '')
                generated = False
                password = raw_password
                if not password:
                    password = generate_temporary_password()
                    generated = True
                else:
                    # Keep ready file passwords as-is when they pass the basic
                    # strength rules (length/common/numeric); name-similarity
                    # is intentionally not enforced for bulk imports.
                    from django.contrib.auth.password_validation import UserAttributeSimilarityValidator
                    validators = [v for v in get_password_validators(dj_settings.AUTH_PASSWORD_VALIDATORS)
                                  if not isinstance(v, UserAttributeSimilarityValidator)]
                    try:
                        validate_password(password, password_validators=validators)
                    except DjangoValidationError:
                        password = generate_temporary_password()
                        generated = True
                        messages.append(f'{index}-qator ({row["first_name"]}): parol talabga mos emas — kuchli parol avtomatik yaratildi.')
                user = User(
                    username=username, first_name=row['first_name'], last_name=row['last_name'],
                    email=row.get('email', ''), phone=row.get('phone', ''),
                    telegram_chat_id=str(row.get('telegram_chat_id', '')),
                    role=role, school=school, must_change_password=generated,
                )
                user.set_password(password)
                user.save()

                class_group = fixed_class or _find_class(school, row.get('class_name', ''))
                if row.get('class_name') and not class_group:
                    messages.append(f'{index}-qator ({username}): "{row["class_name"]}" sinfi topilmadi — foydalanuvchi sinfsiz yaratildi.')
                if role == 'student' and class_group is not None:
                    Enrollment.objects.update_or_create(
                        student=user, academic_year=class_group.academic_year,
                        defaults={'class_group': class_group, 'is_active': True})
                if role == 'teacher':
                    catalog = Subject.catalog_for_school(school) if school else Subject.objects.filter(is_global=True)
                    for subject_name in row.get('subjects') or []:
                        subject = catalog.filter(name__iexact=subject_name).first()
                        if subject is None:
                            messages.append(f'{index}-qator ({username}): "{subject_name}" fani katalogda yo‘q — o‘tkazildi.')
                            continue
                        TeacherAssignment.objects.get_or_create(
                            teacher=user, subject=subject, defaults={'class_group': class_group})
                created.append((user, password, generated))
        except Exception as exc:  # one row must never kill the whole import
            messages.append(f'{index}-qator: import xatosi ({exc}) — qator o‘tkazildi.')
    return created, messages


def build_import_template(kind='users'):
    """Ready-made .xlsx template (director/teacher) with examples+instructions."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Foydalanuvchilar'
    headers = ['username', 'password', 'first_name', 'last_name', 'role', 'class_name', 'subjects', 'email']
    sheet.append(headers)
    examples = [
        ['jasur.k', 'Jasur123!', 'Jasur', 'Karimov', 'student', '9-A', '', 'jasur@example.uz'],
        ['dilnoza.r', '', 'Dilnoza', 'Rahimova', 'teacher', '9-A', 'Matematika, Fizika', ''],
        ['madina.s', '', 'Madina', 'S', 'student', '9-A', '', ''],
    ] if kind == 'users' else [
        ['jasur.k', 'Jasur123!', 'Jasur', 'Karimov', 'student', '9-A', '', ''],
        ['madina.s', '', 'Madina', 'Soliha', 'student', '9-A', '', ''],
    ]
    for row in examples:
        sheet.append(row)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='EF1D2B')
        cell.alignment = Alignment(horizontal='center')
    for column in sheet.columns:
        sheet.column_dimensions[get_column_letter(column[0].column)].width = 18
    sheet.freeze_panes = 'A2'
    help_sheet = workbook.create_sheet('Qollanma')
    notes = [
        'School Duel City — Excel import shabloni',
        '',
        'username: tayyor login (bo‘sh bo‘lsa ism-familiyadan avtomatik).',
        'password: tayyor parol (bo‘sh yoki kuchsiz bo‘lsa kuchli parol avtomatik yaratiladi va natijada ko‘rinadi).',
        'role: student / teacher / school_admin / parent (yoki o‘quvchi, ustoz, direktor, ota-ona yozish ham bo‘ladi).',
        'class_name: maktabdagi sinf nomi, masalan 9-A (topilmasa foydalanuvchi sinfsiz yaratiladi).',
        'subjects: faqat ustoz uchun, vergul bilan bir nechta fan (masalan: Matematika, Fizika).',
        'Band loginli qatorlar o‘tkazib yuboriladi, qolganlari baribir qo‘shiladi.',
    ]
    for line in notes:
        help_sheet.append([line])
    help_sheet.column_dimensions['A'].width = 110
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
