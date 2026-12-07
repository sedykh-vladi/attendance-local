"""Persistent group registry. Group changes never mutate seminar snapshots."""
import hashlib, json
from openpyxl import load_workbook
from converter import roster_from_workbook, clean
from engine import require, text, normalized

def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS study_groups (id TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS group_students (group_id TEXT NOT NULL, student_id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(group_id,student_id), FOREIGN KEY(group_id) REFERENCES study_groups(id))")

def group_id(value):
    value=text(value,"group")
    require(len(value)<=80 and "/" not in value,"invalid group name")
    return value

def list_groups(db):
    return [{"group":g,"active_count":sum(x["active"] for x in students(db,g))} for (g,) in db.execute("SELECT id FROM study_groups ORDER BY id")]

def students(db,g):
    require(db.execute("SELECT 1 FROM study_groups WHERE id=?",(g,)).fetchone() is not None,"unknown group")
    return sorted([json.loads(r[0]) for r in db.execute("SELECT data FROM group_students WHERE group_id=?",(g,))],key=lambda r:r["name"].casefold())

def active_roster(db,g):
    result=[{k:v for k,v in r.items() if k!="active"} for r in students(db,g) if r["active"]]
    require(bool(result),"group has no active students")
    return result

def create(db,g):
    g=group_id(g);require(not db.execute("SELECT 1 FROM study_groups WHERE id=?",(g,)).fetchone(),"group already exists")
    db.execute("INSERT INTO study_groups VALUES(?)",(g,));return g

def clean_student(data,sid=None):
    name=text(data.get("name"),"student name")
    sid=sid or hashlib.sha256(normalized(name).encode()).hexdigest()[:16]
    require(bool(normalized(name)),"name must contain letters")
    fields={}
    for field in ("aliases","account_ids"):
        vals=data.get(field,[]);require(isinstance(vals,list) and len(vals)<=100,field+" must be an array")
        fields[field]=sorted(set(text(v,field) for v in vals))
    active=data.get("active",True);require(type(active) is bool,"active must be boolean")
    return {"student_id":sid,"name":name,**fields,"active":active}

def write_student(db,g,data,sid=None):
    previous=students(db,g)
    r=clean_student(data,sid)
    if sid:require(any(x["student_id"]==sid for x in previous),"unknown student")
    else:require(not any(x["student_id"]==r["student_id"] for x in previous),"student already exists; edit the existing record")
    for x in previous:
        if x["student_id"]==r["student_id"]:continue
        require(normalized(x["name"])!=normalized(r["name"]),"duplicate student name")
        require(not set(x["account_ids"]).intersection(r["account_ids"]),"account ID already assigned to another student")
    db.execute("INSERT OR REPLACE INTO group_students VALUES(?,?,?)",(g,r["student_id"],json.dumps(r,ensure_ascii=False)))
    return r

def import_roster(path):
    w=load_workbook(path,read_only=True,data_only=True)
    try:
        if "Сводная" in w.sheetnames:
            # Existing historic format; stable IDs already assigned by converter.
            current=roster_from_workbook(path,"")
            byname={r["name"]:r for r in current}
            for sheet in w:
                if sheet.title=="Сводная":continue
                for row in sheet.iter_rows(min_row=9,min_col=2,max_col=21,values_only=True):
                    r=byname.get(clean(row[0]))
                    if r:
                        # A short first name alone is not a durable identity; use confirmed account ID instead.
                        r["aliases"].extend(a.strip() for a in clean(row[12]).split(";") if len(a.split())>=2)
            return current
        s=w.active;rows=list(s.values);require(bool(rows),"empty roster")
        found=None
        for i,row in enumerate(rows[:20]):
            normalized_headers=[clean(x).casefold().replace(".","") for x in row]
            if "фио" in normalized_headers:
                found=(i,normalized_headers);break
        require(found is not None,"expected sheet Сводная or column ФИО")
        i,headers=found;name_col=headers.index("фио")
        account_col=headers.index("id аккаунтов") if "id аккаунтов" in headers else None
        alias_col=headers.index("псевдонимы") if "псевдонимы" in headers else None
        out=[]
        for row in rows[i+1:]:
            name=clean(row[name_col])
            if not name:continue
            aliases=[a.strip() for a in clean(row[alias_col]).split(";") if a.strip()] if alias_col is not None else []
            parts=name.split()
            if len(parts)==3:aliases.append(" ".join(parts[:2]))
            ids=[a.strip() for a in clean(row[account_col]).split(",") if a.strip()] if account_col is not None else []
            out.append({"name":name,"aliases":aliases,"account_ids":ids})
        return out
    finally:w.close()

def import_group(db,g,rows):
    require(0<len(rows)<=2000,"roster must contain 1–2000 students")
    create(db,g)
    for row in rows:write_student(db,g,row)
    return students(db,g)
