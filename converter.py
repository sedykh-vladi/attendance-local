"""Convert an MTS Link .xlsx export to the statistics JSON of Attendance API.
Requires openpyxl. Personal contact information is used locally for matching only.
"""
import argparse, collections, datetime as dt, hashlib, json, pathlib, re
from openpyxl import load_workbook
from engine import calculate, normalized, require

def clean(x): return str(x or "").strip()
def key(*xs): return tuple(clean(x).casefold() for x in xs)
def rows(sheet):
    it=iter(sheet.values); header=next(it)
    for r in it:
        if any(x is not None for x in r): yield dict(zip(header,r))
def date_time(x):
    return x if isinstance(x,dt.datetime) else dt.datetime.fromisoformat(clean(x))
def seconds(x):
    if x is None or clean(x) in ("","Нет информации"): return None
    if isinstance(x,dt.timedelta): return round(x.total_seconds())
    if isinstance(x,dt.time): return x.hour*3600+x.minute*60+x.second
    h,m,s=map(int,clean(x).split(":"));return h*3600+m*60+s
def offset(value,start):
    if isinstance(value,dt.datetime): return int((value-start).total_seconds())
    if isinstance(value,dt.time): t=value
    else:
        s=clean(value)
        if " " in s: return int((date_time(s)-start).total_seconds())
        t=dt.time.fromisoformat(s)
    result=dt.datetime.combine(start.date(),t)
    if result < start-dt.timedelta(hours=12):result+=dt.timedelta(days=1)
    return int((result-start).total_seconds())

def roster_from_workbook(path,day):
    w=load_workbook(path,read_only=True,data_only=True)
    roster={}
    for row in w["Сводная"].iter_rows(min_row=9, min_col=2,max_col=2,values_only=True):
        name=clean(row[0])
        if not name:continue
        sid=hashlib.sha256(normalized(name).encode()).hexdigest()[:16]
        require(sid not in roster,"duplicate roster name")
        parts=name.split()
        aliases=[name]
        if len(parts)==3: aliases.append(" ".join(parts[:2]))
        roster[sid]={"student_id":sid,"name":name,"aliases":aliases,"account_ids":[]}
    by_name={r["name"]:r for r in roster.values()}
    # Historical workbook explicitly records previously matched names and camera/account IDs.
    # Short aliases from the relevant day only; stable account IDs also carry across days.
    for sheet in w:
        if sheet.title=="Сводная":continue
        for row in sheet.iter_rows(min_row=9,min_col=2,max_col=21,values_only=True):
            s=by_name.get(clean(row[0]))
            if not s:continue
            if sheet.title==day:
                s["aliases"].extend(x.strip() for x in clean(row[12]).split(";") if x.strip())
            s["account_ids"].extend(re.findall(r"\d+",clean(row[19])))
    for r in roster.values():
        r["aliases"]=sorted(set(r["aliases"]));r["account_ids"]=sorted(set(r["account_ids"]))
    w.close();return list(roster.values())

def convert(source, roster_path, group, saved_roster=None):
    w=load_workbook(source,read_only=True,data_only=True)
    info=dict(w["Информация"].values)
    start=date_time(info["Время старта мероприятия"]);end=date_time(info["Время завершения мероприятия"])
    duration=int((end-start).total_seconds());day=start.strftime("%d.%m.%Y")
    students=json.loads(json.dumps(saved_roster)) if saved_roster is not None else roster_from_workbook(roster_path,day)
    members={r["student_id"]:r for r in students}
    aliases=collections.defaultdict(set);known={}
    for s in students:
        for a in [s["name"]]+s["aliases"]:aliases[normalized(a)].add(s["student_id"])
        for a in s["account_ids"]:
            require(a not in known or known[a]==s["student_id"],"account ID assigned to several students")
            known[a]=s["student_id"]
    accounts={}; index=collections.defaultdict(list); report={"seminar_date":day,"duration_seconds":duration,"source_precision":"minute","same_minute_sessions":0,"session_rows":0,"not_visited_rows":0,"unmatched_sessions":[],"unidentified_accounts":[],"mapping":[]}
    for u in rows(w["Участники"]):
        if not u.get("User ID"):continue
        aid=clean(u["User ID"]); name=clean(u.get("Имя в чате")) or " ".join(filter(None,[clean(u.get("Имя")),clean(u.get("Фамилия"))])) or "Без имени"
        real=" ".join(filter(None,[clean(u.get("Имя")),clean(u.get("Фамилия"))]))
        if "@" in name:name=real if real and "@" not in real else "Без имени"
        require(aid not in accounts,"duplicate account ID: "+aid)
        exclude=clean(u.get("Роль")) in {"Администратор","Ведущий","Организатор"} or ("седых" in normalized(name) and "владислав" in normalized(name))
        candidate=aliases[normalized(name)]|aliases[normalized(real)]
        sid=known.get(aid) or (next(iter(candidate)) if len(candidate)==1 else None)
        if sid and not exclude:
            members[sid]["account_ids"].append(aid)
            report["mapping"].append({"account_id":aid,"student_id":sid,"basis":"prior_id" if aid in known else "name_or_prior_alias"})
        elif not exclude: report["unidentified_accounts"].append({"account_id":aid,"name":name})
        accounts[aid]={"account_id":aid,"name":name,"connections":[],"messages":int(u.get("Кол-во сообщений") or 0),"reactions":int(u.get("Количество отправленных эмодзи реакций") or 0),"speech_seconds":seconds(u.get("Сколько времени говорил, чч:мм:сс")),"excluded":exclude}
        index[key(u.get("Имя"),u.get("Фамилия"),u.get("Email"),u.get("Имя в чате"),u.get("Дата регистрации"))].append((aid,u))
    for s in rows(w["Сеансы входов"]):
        enter=s.get("Время входа");leave=s.get("Время выхода")
        if clean(enter) in ("","Не посетил") or clean(leave) in ("","Не посетил"):
            report["not_visited_rows"]+=1;continue
        report["session_rows"]+=1
        candidates=index[key(s.get("Имя"),s.get("Фамилия"),s.get("Email"),s.get("Имя в чате"),s.get("Дата регистрации"))]
        a,b=offset(enter,start),offset(leave,start)
        if b<a:b+=86400
        if len(candidates)>1:
            fits=[]
            for aid,u in candidates:
                lo=offset(u["Время входа (первый)"],start);hi=offset(u["Время выхода (последний)"],start)
                if lo<=a<=b<=hi:fits.append((aid,u))
            exact=[(aid,u) for aid,u in fits if offset(u["Время входа (первый)"],start)==a and offset(u["Время выхода (последний)"],start)==b]
            candidates=exact if len(exact)==1 else fits
        if len(candidates)!=1:
            report["unmatched_sessions"].append({"name":clean(s.get("Имя в чате")),"start":str(enter),"end":str(leave),"candidate_ids":[x[0] for x in candidates]});continue
        aid,u=candidates[0]
        if a==b:
            report["same_minute_sessions"]+=1
            pct=clean(s.get("Процент от общего времени")).replace(",",".").strip("%")
            # The percentage is rounded; estimate short duration, minimum 1 second for a recorded connection.
            length=max(1,min(59,round(float(pct or 0)*duration/100)))
            b=a+length
        if b>a:
            accounts[aid]["connections"].append([a,b])
    w.close()
    require(not report["unmatched_sessions"],"unmatched session rows: "+json.dumps(report["unmatched_sessions"],ensure_ascii=False))
    for s in students:s["account_ids"]=sorted(set(s["account_ids"]))
    data={"seminar_id":group+"-"+start.date().isoformat(),"duration_seconds":duration,"students":students,"participants":list(accounts.values())}
    result=calculate(data)
    report.update({"students":len(students),"participants":len(accounts),"mapped_accounts":len(report["mapping"]),"present_students":sum(x["attendance_seconds"]>0 for x in result["students"]),"unidentified_count":len(result["unidentified"])})
    return data,report

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("source",type=pathlib.Path);p.add_argument("--roster",required=True,type=pathlib.Path);p.add_argument("--group",default="DEMO");p.add_argument("--output",required=True,type=pathlib.Path);p.add_argument("--report",type=pathlib.Path)
    a=p.parse_args();data,report=convert(a.source,a.roster,a.group)
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if a.report:a.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in ("mapping","unidentified_accounts","unmatched_sessions")},ensure_ascii=False))
if __name__=="__main__":main()
