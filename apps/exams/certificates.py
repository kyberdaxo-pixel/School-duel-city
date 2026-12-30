"""Certificate PDF (with QR verification) for high exam results."""
import html
import os
from io import BytesIO


def _site_base():
    url = (os.environ.get('SITE_URL') or '').rstrip('/')
    if url:
        return url
    webhook = (os.environ.get('TELEGRAM_WEBHOOK_URL') or '').rstrip('/')
    if webhook:
        parts = webhook.split('/')
        if len(parts) >= 3:
            return '/'.join(parts[:3])
    return 'https://schoolsduelcity.vercel.app'


def verify_url(cert):
    return f"{_site_base()}/certificates/{cert.code}/"


def certificate_pdf_response(cert):
    from django.http import HttpResponse
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from apps.reports.services import _pdf_font

    def esc(text):
        return html.escape(str(text or ''))

    output = BytesIO()
    font = _pdf_font()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4), rightMargin=18 * mm, leftMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    for name in ('Title', 'Heading1', 'Heading2', 'Normal'):
        if name in styles:
            styles[name].fontName = font
    styles['Title'].fontSize = 30
    styles['Normal'].fontSize = 14
    styles['Normal'].leading = 20

    school_name = cert.user.school.name if cert.user.school else ''
    story = [
        Paragraph('🏆 SERTIFIKAT', styles['Title']),
        Spacer(1, 6 * mm),
        Paragraph(f"<b>{esc(cert.user.display_name)}</b> quyidagi imtihonda yuqori natijaga erishdi:", styles['Normal']),
        Spacer(1, 4 * mm),
        Paragraph(esc(cert.title), styles['Heading1']),
        Spacer(1, 4 * mm),
        Paragraph(f"🏫 Maktab: {esc(school_name)}", styles['Normal']),
        Paragraph(f"📚 Fan: {esc(cert.subject.name if cert.subject else '')}", styles['Normal']),
        Paragraph(f"📊 Natija: <b>{esc(cert.score_text)}</b>", styles['Normal']),
        Paragraph(f"🗓 Berilgan sana: {cert.created_at.strftime('%d.%m.%Y')}", styles['Normal']),
        Spacer(1, 8 * mm),
    ]
    # QR block + verify code side by side
    qr_cell = ''
    link = verify_url(cert)
    try:
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        qr = QrCodeWidget(link)
        drawing = Drawing(38 * mm, 38 * mm)
        drawing.add(qr)
        qr_cell = drawing
    except Exception:
        qr_cell = ''
    info = [
        [Paragraph(f"<b>Kod:</b> {esc(cert.code)}", styles['Normal'])],
        [Paragraph(f"<b>Tekshirish:</b> {esc(link)}", styles['Normal'])],
        [Paragraph("Ushbu QR kodni skanerlab, sertifikat haqiqiyligini tekshirish mumkin.", styles['Normal'])],
    ]
    info_table = Table(info, colWidths=[95 * mm])
    info_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), font),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    outer = Table([[info_table, qr_cell]], colWidths=[150 * mm, 60 * mm])
    outer.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), font),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#C9252D')),
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#D9D9D9')),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    story.append(outer)
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph('School Duel City platformasi', styles['Normal']))
    doc.build(story)
    response = HttpResponse(output.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="sertifikat-{cert.code}.pdf"'
    return response
