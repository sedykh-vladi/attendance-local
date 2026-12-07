"""XLSX export from already calculated, persisted API results. No recalculation."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from openpyxl.comments import Comment
from engine import LABELS

REASONS={"camera_total_missing":"Нет данных камеры","camera_state_unknown":"Состояние камеры неизвестно","camera_threshold_uncertain":"Порог камеры не подтверждён","account_found_without_in_seminar_connection":"Аккаунт есть, подключения в пределах семинара нет","not_in_statistics":"Не найден в статистике"}
COLORS={i:color.lstrip("#") for i,(_,color) in LABELS.items()}
DARK="233B50"

def literal(cell,value):
    cell.value=value
    if isinstance(value,str): cell.data_type="s" # prevent spreadsheet formula injection

def header(sheet,row,labels):
    for col,label in enumerate(labels,1):
        c=sheet.cell(row,col);literal(c,label);c.fill=PatternFill("solid",fgColor=DARK);c.font=Font(name="Calibri",bold=True,color="FFFFFF");c.alignment=Alignment(wrap_text=True,vertical="center",horizontal="center")
    sheet.row_dimensions[row].height=30

def status(cell,r):
    if r is None:
        literal(cell,"Нет данных (вне списка)");cell.fill=PatternFill("solid",fgColor="D9D9D9");return
    code=r.get("status_code")
    if code is None: literal(cell,"Неопознанный аккаунт");return
    literal(cell,r["status"]+(" *" if r["needs_review"] else "")+(" (вручную)" if r.get("override") else ""))
    cell.fill=PatternFill("solid",fgColor=COLORS[code])
    cell.font=Font(name="Calibri",color="FFFFFF" if code in (1,4) else "1F2937",bold=code==1)
    cell.alignment=Alignment(wrap_text=True,vertical="center",horizontal="center")
    if r["needs_review"] or r.get("override"):
        notes=[REASONS.get(x,x) for x in r["review_reasons"]]
        if r.get("override"):notes.append("Вручную: "+r["override"]["reason"]+"; автоматически: "+r.get("automatic_status",""))
        cell.comment=Comment("; ".join(notes),"Attendance API")

def configure(sheet, widths, header_row):
    sheet.freeze_panes=f"B{header_row+1}";sheet.sheet_view.showGridLines=False
    for i,w in enumerate(widths,1):sheet.column_dimensions[get_column_letter(i)].width=w
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.orientation="landscape";sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
    sheet.print_title_rows=f"1:{header_row}"

def title(sheet,text,cols):
    literal(sheet.cell(1,1),text);sheet.cell(1,1).font=Font(name="Calibri",size=14,bold=True,color=DARK)
    sheet.merge_cells(start_row=1,start_column=1,end_row=1,end_column=cols);sheet.row_dimensions[1].height=24

def build_xlsx(results):
    if not results:raise ValueError("no results")
    wb=Workbook();summary=wb.active;summary.title="Сводная"
    names={}
    lookups=[]
    for result in results:
        lookup={r["student_id"]:r for r in result["students"]}
        for sid,r in lookup.items():names.setdefault(sid,r["name"])
        lookups.append(lookup)
    title(summary,"Посещаемость — сводная ведомость",len(results)+1)
    literal(summary.cell(2,1),"* — требуется проверка; исходные значения не изменены. Серый — студент вне списка семинара.")
    summary.merge_cells(start_row=2,start_column=1,end_row=2,end_column=len(results)+1)
    summary.row_dimensions[2].height=30;summary.cell(2,1).alignment=Alignment(wrap_text=True)
    header(summary,3,["ФИО"]+[r["seminar_id"] for r in results])
    for i,(sid,name) in enumerate(sorted(names.items(),key=lambda x:x[1].casefold()),4):
        literal(summary.cell(i,1),name);summary.row_dimensions[i].height=32
        for j,lookup in enumerate(lookups,2):status(summary.cell(i,j),lookup.get(sid))
    configure(summary,[42]+[35]*len(results),3)
    summary.auto_filter.ref=f"A3:{get_column_letter(len(results)+1)}{3+len(names)}"
    fields=[("attendance_seconds","Присутствие"),("camera_seconds","Камера"),("camera_unknown_seconds","Камера неизвестно"),("camera_max_seconds","Камера максимум"),("speech_seconds","Время речи"),("reactions","Реакции"),("messages","Сообщения"),("connections","Подключения")]
    for i,result in enumerate(results,1):
        s=wb.create_sheet(f"Семинар {i:02d}")
        title(s,result["seminar_id"],12)
        literal(s.cell(2,1),"Длительность семинара");s.cell(2,2,result["duration_seconds"]/86400).number_format="[h]:mm:ss"
        p=result.get("thresholds",{"presence_percent":75,"camera_percent":60})
        literal(s.cell(3,1),f'Порог присутствия: {p["presence_percent"]}%; порог камеры: {p["camera_percent"]}%. * — требуется проверка.')
        s.merge_cells("A3:L3")
        header(s,4,["ФИО","Статус"]+[label for _,label in fields]+["Основание / проверка","ID аккаунтов"])
        def write_row(row,r):
            literal(s.cell(row,1),r["name"]);status(s.cell(row,2),r);s.row_dimensions[row].height=32
            for col,(k,_) in enumerate(fields,3):
                v=r.get(k)
                c=s.cell(row,col)
                if v is not None:c.value=v/86400 if k.endswith("_seconds") else v
                if k.endswith("_seconds"):c.number_format="[h]:mm:ss"
                c.alignment=Alignment(horizontal="right",vertical="center")
            literal(s.cell(row,11),"; ".join([REASONS.get(x,x) for x in r["review_reasons"]]+([f'Пороги: {r["thresholds"]["presence_percent"]}% / {r["thresholds"]["camera_percent"]}%'] if r.get("thresholds") else [])+(["Вручную: "+r["override"]["reason"]+"; автоматически: "+r.get("automatic_status","")] if r.get("override") else [])))
            literal(s.cell(row,12),", ".join(r["account_ids"]))
            for c in (s.cell(row,1),s.cell(row,11),s.cell(row,12)):c.alignment=Alignment(wrap_text=True,vertical="center")
        for row,r in enumerate(sorted(result["students"],key=lambda x:x["name"].casefold()),5):write_row(row,r)
        last=4+len(result["students"]);s.auto_filter.ref=f"A4:L{last}"
        if result["unidentified"]:
            literal(s.cell(last+2,1),"Неопознанные пользователи (не включены в зачёт)")
            s.cell(last+2,1).font=Font(bold=True,color=DARK);s.merge_cells(start_row=last+2,start_column=1,end_row=last+2,end_column=12)
            header(s,last+3,["Имя","Статус"]+[label for _,label in fields]+["Основание / проверка","ID аккаунтов"])
            for row,r in enumerate(result["unidentified"],last+4):write_row(row,r)
        configure(s,[42,35,16,16,18,18,16,12,12,14,45,28],4)
    out=BytesIO();wb.save(out);return out.getvalue()
