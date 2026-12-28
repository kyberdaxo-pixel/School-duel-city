"""Full-platform backup before monthly deletion: PDF + XLSX builders.

The backup contains EVERY exam on the platform with all its questions,
options, correct answers and student results (monthly snapshot archive).
"""
import html
from io import BytesIO

from django.utils import timezone

KIND_LABELS = {
    'single': 'Bir javob',
    'multiple': 'Bir nechta javob',
    'numeric': 'Raqam / formula',
    'essay': 'Ochiq javob',
}


def backup_filenames(now=None):
    stamp = (now or timezone.now()).strftime('%Y-%m-%d')
    return f'zahira_{stamp}.pdf', f'zahira_{stamp}.xlsx'


def _esc(text):
    return html.escape(str(text or '')).replace('\n', '<br/>')


def _all_exams():
    from apps.exams.models import Exam
    return list(
        Exam.objects.select_related('school', 'subject', 'class_group', 'created_by')
        .prefetch_related('questions__options')
        .order_by('school__name', 'title')
    )


def platform_counts():
    from apps.exams.models import Exam, ExamAttempt, Question
    return {
        'exams': Exam.objects.count(),
        'questions': Question.objects.count(),
        'results': ExamAttempt.objects.count(),
    }


def build_platform_backup_pdf(exams=None, now=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

    from apps.reports.services import _pdf_font, exam_rows

    exams = _all_exams() if exams is None else list(exams)
    now = now or timezone.now()
    output = BytesIO()
    font = _pdf_font()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=16 * mm, leftMargin=16 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    for name in ('Title', 'Heading2', 'Heading3', 'Normal'):
        styles[name].fontName = font
    styles['Normal'].fontSize = 11
    styles['Normal'].leading = 15
    letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    story = [
        Paragraph('School Duel City — platforma zahirasi', styles['Title']),
        Paragraph(f"Sana: {now.strftime('%d.%m.%Y %H:%M')} · Imtihonlar: {len(exams)} ta", styles['Normal']),
        Spacer(1, 6 * mm),
    ]
    first = True
    for exam in exams:
        if not first:
            story.append(PageBreak())
        first = False
        story.append(Paragraph(_esc(exam.title), styles['Heading2']))
        story.append(Paragraph(
            f"Maktab: {_esc(exam.school.name if exam.school else '')} · "
            f"Fan: {_esc(exam.subject.name if exam.subject else '')} · "
            f"Sinf: {_esc(exam.class_group.name if exam.class_group else '')} · "
            f"Holat: {_esc(exam.get_status_display())} · "
            f"Savollar: {exam.questions.count()} ta", styles['Normal']))
        story.append(Spacer(1, 3 * mm))
        questions = list(exam.questions.prefetch_related('options'))
        for idx, q in enumerate(questions, start=1):
            story.append(Paragraph(
                f"<b>{idx}. [{_esc(KIND_LABELS.get(q.kind, q.kind))} · {q.points} ball]</b>", styles['Normal']))
            story.append(Paragraph(_esc(q.text), styles['Normal']))
            for oi, opt in enumerate(q.options.all()):
                letter = letters[oi] if oi < len(letters) else str(oi + 1)
                mark = ' ✅' if opt.is_correct else ''
                story.append(Paragraph(f"&nbsp;&nbsp;{letter}) {_esc(opt.text)}{mark}", styles['Normal']))
            if q.kind == 'numeric' and q.correct_numeric_answer:
                story.append(Paragraph(f"<i>To‘g‘ri javob: {_esc(q.correct_numeric_answer)}</i>", styles['Normal']))
            if q.explanation:
                story.append(Paragraph(f"<i>Izoh: {_esc(q.explanation)}</i>", styles['Normal']))
            story.append(Spacer(1, 2 * mm))
        # Results table
        rows = exam_rows(exam)
        story.append(Paragraph(f'Natijalar ({len(rows)} ta)', styles['Heading3']))
        data = [['O‘quvchi', 'Sinf', 'Ball', 'Foiz', 'Holat']]
        for row in rows:
            data.append([row['student'], row['class_group'], f"{row['score']}/{row['max_score']}",
                         f"{row['percent']}%", row['status']])
        if len(data) == 1:
            data.append(['—', '—', '—', '—', 'Natija yo‘q'])
        table = Table(data, repeatRows=1, colWidths=[62 * mm, 30 * mm, 28 * mm, 22 * mm, 32 * mm])
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font), ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#C9252D')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#D9D9D9')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        story.append(table)
    doc.build(story)
    return output.getvalue()


def _style_sheet(ws):
    from openpyxl.styles import Alignment, Font, PatternFill
    ws.freeze_panes = 'A2'
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='C9252D')
        cell.alignment = Alignment(horizontal='center')
    for column in ws.columns:
        width = min(max(len(str(cell.value or '')) for cell in column) + 2, 70)
        ws.column_dimensions[column[0].column_letter].width = width


def build_platform_backup_xlsx(exams=None):
    from openpyxl import Workbook

    from apps.reports.services import exam_rows

    exams = _all_exams() if exams is None else list(exams)
    workbook = Workbook()

    # Sheet 1: exams
    ws = workbook.active
    ws.title = 'Imtihonlar'
    ws.append(['ID', 'Sarlavha', 'Maktab', 'Fan', 'Sinf', 'Holat', 'Boshlanish', 'Tugash',
               'Savollar', 'Yaratuvchi', 'Yaratilgan'])
    for exam in exams:
        ws.append([
            exam.id, exam.title, exam.school.name if exam.school else '',
            exam.subject.name if exam.subject else '',
            exam.class_group.name if exam.class_group else '',
            exam.get_status_display(),
            exam.starts_at.strftime('%d.%m.%Y %H:%M') if exam.starts_at else '',
            exam.ends_at.strftime('%d.%m.%Y %H:%M') if exam.ends_at else '',
            exam.questions.count(),
            exam.created_by.username if exam.created_by else '',
            exam.created_at.strftime('%d.%m.%Y %H:%M') if exam.created_at else '',
        ])
    _style_sheet(ws)

    # Sheet 2: questions
    ws2 = workbook.create_sheet('Savollar')
    ws2.append(['Imtihon ID', 'Imtihon', '№', 'Turi', 'Ball', 'Savol matni',
                'Variantlar', 'To‘g‘ri javob', 'Izoh'])
    letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    for exam in exams:
        for idx, q in enumerate(exam.questions.prefetch_related('options'), start=1):
            options = list(q.options.all())
            variants = ' | '.join(
                f"{letters[i] if i < len(letters) else i + 1}) {o.text}" for i, o in enumerate(options))
            if q.kind == 'numeric':
                correct = q.correct_numeric_answer or ''
            elif q.kind == 'essay':
                correct = 'Ochiq javob'
            else:
                correct = ', '.join(o.text for o in options if o.is_correct)
            ws2.append([exam.id, exam.title, idx, KIND_LABELS.get(q.kind, q.kind), q.points,
                        q.text, variants, correct, q.explanation or ''])
    _style_sheet(ws2)

    # Sheet 3: results
    ws3 = workbook.create_sheet('Natijalar')
    ws3.append(['Imtihon ID', 'Imtihon', 'Maktab', 'O‘quvchi', 'Username', 'Sinf',
                'Ball', 'Maksimal ball', 'Foiz', 'Holat', 'Yuborilgan'])
    for exam in exams:
        for row in exam_rows(exam):
            ws3.append([
                exam.id, exam.title, exam.school.name if exam.school else '',
                row['student'], row['username'], row['class_group'],
                float(row['score'] or 0), row['max_score'], row['percent'], row['status'],
                row['submitted_at'].strftime('%d.%m.%Y %H:%M') if row['submitted_at'] else '',
            ])
    _style_sheet(ws3)

    # Sheet 4: audit logs that are about to be pruned by the monthly cleanup
    # (sent to the backup channels together with questions/results).
    from datetime import timedelta
    from apps.audit.models import AuditLog
    cutoff = timezone.now() - timedelta(days=30)
    ws4 = workbook.create_sheet('Loglar')
    ws4.append(['Sana', 'Amal', 'Aktor', 'Maktab', 'Obyekt', 'Tavsif', 'IP'])
    for log in AuditLog.objects.filter(created_at__lt=cutoff).select_related('actor', 'school').order_by('id'):
        ws4.append([
            log.created_at.strftime('%d.%m.%Y %H:%M') if log.created_at else '',
            log.action, log.actor.username if log.actor else '',
            log.school.name if log.school else '',
            f'{log.object_type}#{log.object_id}' if log.object_type else '',
            log.description or '', str(log.ip_address or ''),
        ])
    _style_sheet(ws4)

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
