"""One-click PDF export of exam question banks (reportlab)."""
import html
from io import BytesIO

from django.http import HttpResponse

from apps.reports.services import _pdf_font

KIND_LABELS = {
    'single': 'Bir javob',
    'multiple': 'Bir nechta javob',
    'numeric': 'Raqam / formula',
    'essay': 'Ochiq javob',
}


def _esc(text):
    return html.escape(str(text or '')).replace('\n', '<br/>')


def build_questions_pdf(exams, title='Savollar banki'):
    """Render one or many exams (with all questions+options) into a PDF.

    Includes an answer-key section at the end of each exam so teachers can
    print clean student copies and still check answers quickly.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle, PageBreak)
    from reportlab.lib.styles import getSampleStyleSheet

    output = BytesIO()
    font = _pdf_font()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=16 * mm, leftMargin=16 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    styles['Title'].fontName = font
    styles['Heading2'].fontName = font
    styles['Heading3'].fontName = font
    styles['Normal'].fontName = font
    styles['Normal'].fontSize = 11
    styles['Normal'].leading = 15
    letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    story = [Paragraph(_esc(title), styles['Title'])]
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
            f"Savollar: {exam.questions.count()} ta", styles['Normal']))
        story.append(Spacer(1, 4 * mm))
        questions = list(exam.questions.prefetch_related('options'))
        for idx, q in enumerate(questions, start=1):
            kind = KIND_LABELS.get(q.kind, q.kind)
            story.append(Paragraph(f"<b>{idx}. [{_esc(kind)} · {q.points} ball]</b>", styles['Normal']))
            story.append(Paragraph(_esc(q.text), styles['Normal']))
            if q.image:
                story.append(Paragraph(f"<i>[Rasm: { _esc(q.image.name) }]</i>", styles['Normal']))
            options = list(q.options.all())
            for oi, opt in enumerate(options):
                letter = letters[oi] if oi < len(letters) else str(oi + 1)
                story.append(Paragraph(f"&nbsp;&nbsp;{letter}) {_esc(opt.text)}", styles['Normal']))
            if q.explanation:
                story.append(Paragraph(f"<i>Izoh: {_esc(q.explanation)}</i>", styles['Normal']))
            story.append(Spacer(1, 3 * mm))
        # Answer key
        story.append(Paragraph('Javoblar kaliti', styles['Heading3']))
        data = [['№', 'To‘g‘ri javob']]
        for idx, q in enumerate(questions, start=1):
            if q.kind == 'numeric':
                answer = q.correct_numeric_answer or '—'
            elif q.kind == 'essay':
                answer = 'Ochiq javob (tekshiruvchi baholaydi)'
            else:
                correct = [letters[oi] for oi, o in enumerate(q.options.all()) if o.is_correct]
                texts = [o.text for o in q.options.all() if o.is_correct]
                answer = ', '.join(f"{c}) {t}" for c, t in zip(correct, texts)) or '—'
            data.append([str(idx), _esc(answer)])
        if len(data) == 1:
            data.append(['—', 'Savollar yo‘q'])
        table = Table(data, colWidths=[14 * mm, 150 * mm], repeatRows=1)
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font), ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#C9252D')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#D9D9D9')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        story.append(table)
    doc.build(story)
    return output.getvalue()


def questions_pdf_response(exams, filename='savollar-banki.pdf', title='Savollar banki'):
    payload = build_questions_pdf(list(exams), title=title)
    response = HttpResponse(payload, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
