from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from apps.core.services import attendance_for_exam


def exam_rows(exam):
    rows = []
    attempts = exam.attempts.filter(
        status__in=['submitted', 'auto_submitted'], student__school=exam.school
    ).select_related('student').prefetch_related('student__enrollments__class_group').order_by('student__last_name', 'student__first_name')
    for attempt in attempts:
        enrollment = attempt.student.enrollments.filter(academic_year=exam.academic_year, is_active=True).select_related('class_group').first()
        rows.append({
            'student': attempt.student.display_name,
            'username': attempt.student.username,
            'class_group': enrollment.class_group.name if enrollment else (exam.class_group.name if exam.class_group else ''),
            'score': attempt.score,
            'max_score': attempt.max_score,
            'percent': attempt.percentage,
            'status': attempt.get_status_display(),
            'submitted_at': attempt.submitted_at,
        })
    return rows


def weak_topics(exam):
    topics = []
    for question in exam.questions.prefetch_related('answers'):
        answers = list(question.answers.filter(
            attempt__status__in=['submitted', 'auto_submitted'],
            attempt__student__school=exam.school,
        ))
        if not answers:
            continue
        correct = sum(1 for answer in answers if answer.is_correct)
        topics.append({'question': question.text, 'correct_percent': round(correct * 100 / len(answers), 1), 'answers': len(answers)})
    return sorted(topics, key=lambda item: item['correct_percent'])


def export_xlsx(exam, rows=None):
    rows = rows if rows is not None else exam_rows(exam)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Natijalar'
    headers = ['O‘quvchi', 'Username', 'Sinf', 'Ball', 'Maksimal ball', 'Foiz', 'Holat', 'Yuborilgan']
    sheet.append(headers)
    for row in rows:
        sheet.append([row['student'], row['username'], row['class_group'], float(row['score']), row['max_score'], row['percent'], row['status'], row['submitted_at'].strftime('%d.%m.%Y %H:%M') if row['submitted_at'] else ''])
    attendance = workbook.create_sheet('95% qatnashuv')
    info = attendance_for_exam(exam)
    attendance.append(['Ko‘rsatkich', 'Qiymat'])
    attendance.append(['Sinf o‘quvchilari', info['total']])
    attendance.append(['Imtihonlangan', info['attempted']])
    attendance.append(['Qatnashuv (%)', float(info['percent'])])
    attendance.append(['95% qoidasini qo‘llash', 'Ha' if info['applies'] else 'Yo‘q'])
    weak = workbook.create_sheet('Zaif mavzular')
    weak.append(['Savol', 'To‘g‘ri javob (%)', 'Javoblar'])
    for topic in weak_topics(exam):
        weak.append([topic['question'], topic['correct_percent'], topic['answers']])
    for ws in workbook.worksheets:
        ws.freeze_panes = 'A2'
        for cell in ws[1]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='C9252D')
            cell.alignment = Alignment(horizontal='center')
        for column in ws.columns:
            width = min(max(len(str(cell.value or '')) for cell in column) + 2, 60)
            ws.column_dimensions[column[0].column_letter].width = width
    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(output.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="exam_{exam.id}_results.xlsx"'
    return response


def _pdf_font():
    # DejaVu provides Uzbek Cyrillic glyphs when it is available on the host.
    from pathlib import Path
    path = Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    if path.exists():
        pdfmetrics.registerFont(TTFont('PlatformSans', str(path)))
        return 'PlatformSans'
    return 'Helvetica'


def export_pdf(exam, rows=None):
    rows = rows if rows is not None else exam_rows(exam)
    output = BytesIO()
    font = _pdf_font()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    styles['Title'].fontName = font
    styles['Normal'].fontName = font
    story = [Paragraph(exam.school.display_name, styles['Title']), Paragraph(f'Shanba bayonnomasi · {exam.title}', styles['Heading2']), Spacer(1, 6 * mm)]
    info = attendance_for_exam(exam)
    story.append(Paragraph(f'Sinf: {exam.class_group} · Fan: {exam.subject} · Qatnashuv: {info["percent"]}%', styles['Normal']))
    story.append(Spacer(1, 5 * mm))
    data = [['O‘quvchi', 'Sinf', 'Ball', 'Foiz', 'Holat']]
    for row in rows:
        data.append([row['student'], row['class_group'], f'{row["score"]}/{row["max_score"]}', f'{row["percent"]}%', row['status']])
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), font), ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#C9252D')), ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#D9D9D9')), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    story.append(table)
    story.append(Spacer(1, 12 * mm))
    story.append(Paragraph(f'Imzo: {exam.school.signature_text or "________________"}    Muhr: {exam.school.stamp_text or "________________"}', styles['Normal']))
    doc.build(story)
    response = HttpResponse(output.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="exam_{exam.id}_bayonnoma.pdf"'
    return response


def class_report_rows(class_group):
    from apps.schools.services import class_report_data
    return class_report_data(class_group)


def export_class_xlsx(class_group):
    from openpyxl.chart import BarChart, Reference
    rows = class_report_rows(class_group)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Sinf hisoboti'
    sheet.append([f"Sinf hisoboti · {class_group.name} · {class_group.school.name}"])
    sheet.append(['O‘quvchi', 'Login', 'Imtihonlar soni', 'O‘rtacha (%)', 'Eng yaxshi (%)'])
    for row in rows:
        sheet.append([row['student'].display_name, row['student'].username, row['attempts'],
                      row['average'], row['best']])
    if rows:
        chart = BarChart()
        chart.type = 'col'
        chart.title = f"{class_group.name} — o‘quvchilar o‘rtacha natijasi (%)"
        chart.y_axis.title = 'Foiz'
        chart.x_axis.title = 'O‘quvchi'
        chart.height = 9
        chart.width = 18
        data = Reference(sheet, min_col=4, min_row=2, max_row=2 + len(rows))
        cats = Reference(sheet, min_col=1, min_row=3, max_row=2 + len(rows))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.shape = 4
        sheet.add_chart(chart, 'A' + str(4 + len(rows)))
    summary = workbook.create_sheet('Xulosa')
    average = round(sum(r['average'] for r in rows) / len(rows), 1) if rows else 0
    summary.append(['Sinf', class_group.name])
    summary.append(['Maktab', class_group.school.name])
    summary.append(['O‘quvchilar', len(rows)])
    summary.append(['Sinf o‘rtacha (%)', average])
    for ws in workbook.worksheets:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(output.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="class_{class_group.id}_report.xlsx"'
    return response


def export_class_pdf(class_group):
    from reportlab.graphics.shapes import Drawing, Rect, String
    from reportlab.lib.units import mm
    rows = class_report_rows(class_group)
    output = BytesIO()
    font = _pdf_font()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    styles['Title'].fontName = font
    styles['Normal'].fontName = font
    styles['Heading2'].fontName = font
    story = [Paragraph(class_group.school.display_name, styles['Title']),
             Paragraph(f'Sinf hisoboti · {class_group.name}', styles['Heading2']), Spacer(1, 4 * mm)]
    # Diagram: horizontal bars of each student's average percentage.
    if rows:
        width = 170 * mm
        bar_height = 6 * mm
        drawing = Drawing(width, max(len(rows) * (bar_height + 3 * mm), 20 * mm))
        y = drawing.height
        for row in rows:
            y -= bar_height + 3 * mm
            name = (row['student'].display_name or '')[:28]
            drawing.add(String(0, y + 1.5 * mm, name, fontName=font, fontSize=8))
            drawing.add(Rect(52 * mm, y, width * 0.62, bar_height, fillColor=colors.Color(0.93, 0.11, 0.17), strokeColor=None))
            drawing.add(Rect(52 * mm, y, width * 0.62 * row['average'] / 100.0, bar_height, fillColor=colors.HexColor('#11111B'), strokeColor=None))
            drawing.add(String(52 * mm + width * 0.62 + 3 * mm, y + 1.5 * mm, f"{row['average']}%", fontName=font, fontSize=8))
        story.append(drawing)
        story.append(Spacer(1, 6 * mm))
    data = [['O‘quvchi', 'Imtihonlar', 'O‘rtacha (%)', 'Eng yaxshi (%)']]
    for row in rows:
        data.append([row['student'].display_name, str(row['attempts']), f"{row['average']}%", f"{row['best']}%"])
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), font), ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#EF1D2B')), ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#D9D9D9')), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    story.append(table)
    doc.build(story)
    response = HttpResponse(output.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="class_{class_group.id}_report.pdf"'
    return response
