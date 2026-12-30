from io import BytesIO
from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from apps.reports.services import _pdf_font


def diploma_pdf(duel, school):
    entry = duel.entries.filter(school=school).select_related('class_group').first()
    output = BytesIO()
    font = _pdf_font()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=25 * mm, leftMargin=25 * mm, topMargin=25 * mm, bottomMargin=25 * mm)
    styles = getSampleStyleSheet()
    for style in styles.byName.values():
        style.fontName = font
    title = 'Duel City · Diplom' if entry and entry.is_winner else 'Duel City · Ishtirok diplom'
    story = [Paragraph(title, styles['Title']), Spacer(1, 12 * mm), Paragraph(f'{school.display_name}', styles['Heading2']), Spacer(1, 8 * mm)]
    story.append(Paragraph(f'{duel.name} bellashuvida ishtirok etingiz.', styles['Normal']))
    if entry:
        story.append(Spacer(1, 8 * mm))
        data = [['Ko‘rsatkich', 'Qiymat'], ['O‘rtacha ball', str(entry.average_score)], ['Qatnashuv', f'{entry.attendance_percent}%'], ['ELO', f'{entry.elo_before} → {entry.elo_after}']]
        table = Table(data)
        table.setStyle(TableStyle([('FONTNAME', (0, 0), (-1, -1), font), ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#C9252D')), ('TEXTCOLOR', (0, 0), (-1, 0), colors.white), ('GRID', (0, 0), (-1, -1), .3, colors.HexColor('#DDDDDD'))]))
        story.append(table)
    story += [Spacer(1, 18 * mm), Paragraph(f'Sana: {duel.ends_at:%d.%m.%Y}', styles['Normal']), Spacer(1, 10 * mm), Paragraph('Imzo: ____________________    Muhr: ____________________', styles['Normal'])]
    doc.build(story)
    response = HttpResponse(output.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="duel_{duel.id}_{school.id}_diploma.pdf"'
    return response
