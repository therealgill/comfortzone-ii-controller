"""Download formats for the history data (CSV here; JSON is the data itself)."""
import csv
import io
import re

_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def cell(v):
    """A text cell that a spreadsheet will not treat as a formula."""
    if isinstance(v, str) and v.startswith(_FORMULA):
        return "'" + v
    return "" if v is None else v


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or "export"


def history_csv(ex):
    """One row per zone per sample; one pair of columns per room sensor. UTF-8 with a byte-order mark
    so Excel opens degree signs and accents correctly."""
    sensors = list(ex["meta"]["room_sensors"].items())
    head = list(ex["columns"])
    for sid, name in sensors:
        head += [f"room {name} temperature", f"room {name} humidity_percent"]
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow([cell(h) for h in head])
    for p in ex["points"]:
        row = [cell(p[c]) for c in ex["columns"]]
        for sid, _ in sensors:
            r = p["room_sensors"].get(sid) or {}
            row += [cell(r.get("temp")), cell(r.get("humidity"))]
        w.writerow(row)
    return "\ufeff" + out.getvalue()


def runtime_csv(summary):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    cols = ["day", "cooling_hours", "heating_hours", "backup_heat_hours", "blower_hours", "estimated_kwh",
            "estimated_cost", "cost_incomplete"]
    w.writerow(cols)
    for d in summary["days"]:
        w.writerow([d["day"], round(d["cool_h"], 3), round(d["heat_h"], 3), round(d["aux_h"], 3), round(d["fan_h"], 3),
                    round(d["kwh"], 3), round(d["cost"], 2) if summary["configured"] else "", "yes" if d["partial"] else ""])
    return "\ufeff" + out.getvalue()


# ---------------------------------------------------------------------------------------------
# Excel and PDF
# ---------------------------------------------------------------------------------------------
import datetime as _dt


def _local(ts):
    return _dt.datetime.fromtimestamp(ts).replace(microsecond=0)        # Excel has no time zones


def _by_zone(ex):
    out = {z["n"]: [] for z in ex["meta"]["zones"]}
    for p in ex["points"]:
        out[p["zone"]].append(p)
    return out


def _stats(pts):
    t = [p["temperature"] for p in pts if p["temperature"] is not None]
    return (min(t), max(t), sum(t) / len(t)) if t else None


def history_xlsx(ex, runtime=None):
    """A workbook: Summary, one sheet per zone (real dates and numbers, filters, a chart) and Run time."""
    from openpyxl import Workbook
    from openpyxl.chart import LineChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDE7EB")
    m = ex["meta"]
    ws.append(["ComfortZone II history"]); ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Exported", m["exported_at"].replace("T", " ")[:16]])
    ws.append(["Period", f"last {m['hours']} hours"])
    ws.append(["Units", "degrees Fahrenheit"])
    ws.append(["Outdoor", "The panel's sensor, or the forecast location's temperature when the panel has none"])
    ws.append([])
    ws.append(["Zone", "Readings", "Lowest", "Highest", "Average"])
    for c in ws[7]:
        c.font, c.fill = bold, head_fill
    zones = _by_zone(ex)
    for z in m["zones"]:
        st = _stats(zones[z["n"]])
        ws.append([cell(z["name"]), len(zones[z["n"]])] + ([round(v, 1) for v in st] if st else ["", "", ""]))
    ws.column_dimensions["A"].width = 24
    for col in "BCDE":
        ws.column_dimensions[col].width = 12

    sensors = list(m["room_sensors"].items())
    cols = ["Time", "Temperature", "Heat to", "Cool to", "Vents %", "Outdoor", "Mode", "Equipment", "Humidity %"]
    for z in m["zones"]:
        pts = zones[z["n"]]
        name = "".join(ch for ch in z["name"] if ch not in '[]:*?/\\')[:28] or f"Zone {z['n']}"
        sh = wb.create_sheet(name)
        sh.append(cols + [cell(f"{n} temp") for _, n in sensors])
        for c in sh[1]:
            c.font, c.fill, c.alignment = bold, head_fill, Alignment(horizontal="center")
        for p in pts:
            sh.append([_local(p["epoch"]), p["temperature"], p["heat_setpoint"], p["cool_setpoint"], p["vents_percent"],
                       p["outdoor"], cell(p["system_mode"]), cell(p["equipment"]), p["indoor_humidity_percent"]]
                      + [(p["room_sensors"].get(sid) or {}).get("temp") for sid, _ in sensors])
        for r in sh.iter_rows(min_row=2, max_col=1):
            r[0].number_format = "yyyy-mm-dd hh:mm"
        for i, w in enumerate([17, 12, 9, 9, 9, 9, 8, 11, 11] + [14] * len(sensors), 1):
            sh.column_dimensions[get_column_letter(i)].width = w
        sh.freeze_panes = "B2"
        sh.auto_filter.ref = sh.dimensions
        if len(pts) > 1:
            ch = LineChart()
            ch.title, ch.height, ch.width = f"{z['name']} temperature", 9, 22
            ch.y_axis.title, ch.x_axis.number_format = "°F", "m/d h:mm"
            ch.x_axis.delete = ch.y_axis.delete = False
            ch.add_data(Reference(sh, min_col=2, max_col=4, min_row=1, max_row=len(pts) + 1), titles_from_data=True)
            ch.set_categories(Reference(sh, min_col=1, min_row=2, max_row=len(pts) + 1))
            for s in ch.series:
                s.smooth = False
                s.marker.symbol = "none"
            sh.add_chart(ch, f"{get_column_letter(len(cols) + len(sensors) + 2)}2")

    if runtime:
        rs = wb.create_sheet("Run time")
        rs.append(["Day", "Cooling h", "Heating h", "Backup heat h", "Blower h", "Est. kWh", "Est. cost $", "Cost incomplete"])
        for c in rs[1]:
            c.font, c.fill = bold, head_fill
        for d in runtime["days"]:
            rs.append([_dt.datetime.strptime(d["day"], "%Y-%m-%d"), round(d["cool_h"], 2), round(d["heat_h"], 2),
                       round(d["aux_h"], 2), round(d["fan_h"], 2), round(d["kwh"], 1),
                       round(d["cost"], 2) if runtime["configured"] else None, "yes" if d["partial"] else None])
        for r in rs.iter_rows(min_row=2, max_col=1):
            r[0].number_format = "yyyy-mm-dd"
        for i in range(1, 9):
            rs.column_dimensions[get_column_letter(i)].width = 15
        rs.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def history_pdf(ex, runtime=None):
    """A printable report: for each zone a chart, the low/high/average and an hourly table; then run time."""
    from reportlab.graphics.charts.lineplots import LinePlot
    from reportlab.graphics.shapes import Drawing, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    ss = getSampleStyleSheet()
    buf = io.BytesIO()
    m = ex["meta"]
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=0.7 * inch, rightMargin=0.7 * inch, topMargin=0.7 * inch,
                            bottomMargin=0.7 * inch, title="ComfortZone II history", author="ComfortZone II controller")
    story = [Paragraph("ComfortZone II history", ss["Title"]),
             Paragraph(f"Exported {escape(m['exported_at'].replace('T', ' ')[:16])}. Last {m['hours']} hours. "
                       "Degrees Fahrenheit. Outdoor is the panel's sensor, or the forecast location's temperature when the panel has none.",
                       ss["Normal"]), Spacer(1, 10)]
    zones = _by_zone(ex)
    for zi, z in enumerate(m["zones"]):
        pts = zones[z["n"]]
        if zi:
            story.append(PageBreak())
        story.append(Paragraph(escape(z["name"]), ss["Heading2"]))
        st = _stats(pts)
        if not st:
            story.append(Paragraph("No readings in this period.", ss["Normal"]))
            continue
        story.append(Paragraph(f"Lowest {st[0]:.1f}°, highest {st[1]:.1f}°, average {st[2]:.1f}° from {len(pts)} readings.", ss["Normal"]))
        W, H = 7.0 * inch, 2.9 * inch
        d = Drawing(W, H + 14)
        lp = LinePlot()
        lp.x, lp.y, lp.width, lp.height = 34, 26, W - 48, H - 24
        t0 = pts[0]["epoch"]
        def line(key):
            return [((p["epoch"] - t0) / 3600.0, p[key]) for p in pts if p[key] is not None]
        series = [(line("temperature"), colors.HexColor("#10252e"), 1.6), (line("heat_setpoint"), colors.HexColor("#d9780f"), 0.9),
                  (line("cool_setpoint"), colors.HexColor("#1f8fb3"), 0.9)]
        if any(p["outdoor"] is not None for p in pts):
            series.append((line("outdoor"), colors.HexColor("#8a979c"), 0.8))
        series = [s for s in series if len(s[0]) > 1]
        lp.data = [s[0] for s in series]
        for i, s in enumerate(series):
            lp.lines[i].strokeColor, lp.lines[i].strokeWidth = s[1], s[2]
        allv = [v for s in lp.data for _, v in s]
        lo, hi = int(min(allv) // 5 * 5 - 5), int(max(allv) // 5 * 5 + 10)
        lp.yValueAxis.valueMin, lp.yValueAxis.valueMax, lp.yValueAxis.valueStep = lo, hi, 5
        lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = 0, max(1, (pts[-1]["epoch"] - t0) / 3600.0)
        span = lp.xValueAxis.valueMax
        step = next((s for s in (1, 2, 3, 6, 12, 24, 48) if span / s <= 8), 72)
        lp.xValueAxis.valueStep = step
        lp.xValueAxis.labelTextFormat = lambda h, t0=t0: _dt.datetime.fromtimestamp(t0 + h * 3600).strftime("%a %-I%p" if span > 30 else "%-I:%M%p")
        lp.xValueAxis.labels.fontSize = lp.yValueAxis.labels.fontSize = 7
        lp.yValueAxis.gridStrokeColor, lp.yValueAxis.visibleGrid = colors.HexColor("#dde3e6"), 1
        d.add(lp)
        for i, (lbl, col) in enumerate([("room temperature", "#10252e"), ("heat to", "#d9780f"), ("cool to", "#1f8fb3"), ("outdoor", "#8a979c")][:len(series)]):
            d.add(Rect(34 + i * 105, H + 2, 10, 5, fillColor=colors.HexColor(col), strokeColor=None))
            d.add(String(48 + i * 105, H + 1, lbl, fontSize=7))
        story += [d, Spacer(1, 6)]
        rows = [["Time", "Temp", "Heat", "Cool", "Vents %", "Outdoor", "Equipment"]]
        last = None
        for p in pts:                                           # one row per hour keeps the table readable
            h = p["epoch"] // 3600
            if h == last:
                continue
            last = h
            rows.append([_local(p["epoch"]).strftime("%a %b %-d %-I:%M %p"), *(("" if p[k] is None else f"{p[k]:.0f}" if k != "temperature" else f"{p[k]:.1f}")
                                                                              for k in ("temperature", "heat_setpoint", "cool_setpoint", "vents_percent", "outdoor")),
                         p["equipment"] or ""])
        tb = Table(rows, repeatRows=1, colWidths=[1.7 * inch, .7 * inch, .7 * inch, .7 * inch, .8 * inch, .8 * inch, 1.2 * inch])
        tb.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7.5), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dde7eb")),
                                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8f9")]),
                                ("ALIGN", (1, 0), (-2, -1), "RIGHT"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        story += [Paragraph("Hourly readings", ss["Heading3"]), tb]
    if runtime and runtime["days"]:
        story += [PageBreak(), Paragraph("Run time and cost", ss["Heading2"])]
        f = lambda h: f"{h:.1f}" if h >= 0.05 else "–"
        rows = [["Day", "Cooling h", "Heating h", "Backup h", "Blower h", "Est. cost"]]
        for d in reversed(runtime["days"]):
            rows.append([d["day"], f(d["cool_h"]), f(d["heat_h"]), f(d["aux_h"]), f(d["fan_h"]),
                         f"${d['cost']:.2f}{'*' if d['partial'] else ''}" if runtime["configured"] else "–"])
        t = runtime["total"]
        rows.append(["Total", f(t["cool_h"]), f(t["heat_h"]), f(t["aux_h"]), f(t["fan_h"]), f"${t['cost']:.2f}" if runtime["configured"] else "–"])
        tb = Table(rows, repeatRows=1)
        tb.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dde7eb")),
                                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("ALIGN", (1, 0), (-1, -1), "RIGHT")]))
        story.append(tb)
        if runtime["configured"]:
            story.append(Paragraph(f"About {t['kwh']:.0f} kWh of electricity. * some equipment has no rate or power entered, so its cost is left out.", ss["Normal"]))
    doc.build(story)
    return buf.getvalue()
