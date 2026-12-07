"""Deterministic attendance calculation; no external services."""
from collections import defaultdict
import re
import unicodedata

VERSION = "1.3"
LABELS = {1: ("Посещение зачтено", "#166534"), 2: ("Был на семинаре с камерой, но не зачтено", "#BBF7D0"), 3: ("Был на семинаре, камеру не включал", "#FDE047"), 4: ("Не было на семинаре", "#DC2626")}

def require(condition, message):
    if not condition:
        raise ValueError(message)

def integer(x, label, low=0, high=10**9):
    require(type(x) is int and low <= x <= high, f"{label}: expected integer {low}..{high}")
    return x

def normalized(s):
    return ' '.join(sorted(re.findall(r'[^\W\d_]+', unicodedata.normalize('NFKC', s).lower().replace('ё','е'))))

def text(x, label):
    require(isinstance(x,str) and 0 < len(x.strip()) <= 300, f"{label}: expected nonempty string")
    return x.strip()

def calculate(data, thresholds=None, student_thresholds=None):
    thresholds=thresholds or {"presence_percent":75,"camera_percent":60}
    student_thresholds=student_thresholds or {}
    require(isinstance(data,dict), "JSON must be an object")
    seminar = text(data.get("seminar_id"), "seminar_id")
    duration = integer(data.get("duration_seconds"), "duration_seconds", 1, 86400)
    roster = data.get("students")
    participants = data.get("participants")
    require("camera_snapshots" not in data, "send camera_totals, not camera_snapshots")
    totals = data.get("camera_totals", [])
    for label, rows, limit in [("students",roster,2000),("participants",participants,2000),("camera_totals",totals,2000)]:
        require(isinstance(rows,list) and len(rows)<=limit, f"{label}: expected array, max {limit}")
        require(all(isinstance(r,dict) for r in rows), f"{label}: entries must be objects")
    require(len(roster)>0,"students cannot be empty")
    students, aliases, explicit = {}, defaultdict(set), {}
    for student in roster:
        sid=text(student.get("student_id"),"student_id")
        require(sid not in students,"duplicate student_id")
        name=text(student.get("name"),"student name")
        students[sid]=name
        for alias in [name]+student.get("aliases",[]):
            aliases[normalized(text(alias,"alias"))].add(sid)
        for aid in student.get("account_ids",[]):
            aid=text(aid,"account_id")
            require(aid not in explicit,"account_id assigned twice")
            explicit[aid]=sid
    accounts, groups, unknown = {}, defaultdict(list), []
    for p in participants:
        aid=text(p.get("account_id"),"account_id")
        require(aid not in accounts,"duplicate participant account_id")
        name=text(p.get("name"),"participant name")
        intervals=[]
        for x in p.get("connections",[]):
            require(isinstance(x,list) and len(x)==2,"connections: [start,end]")
            a=integer(x[0],"join offset",-86400,172800); b=integer(x[1],"leave offset",-86400,172800)
            require(a<b,"connection start must precede end")
            if max(0,a)<min(duration,b): intervals.append((max(0,a),min(duration,b)))
        metrics={k:integer(p.get(k,0),k) if p.get(k,0) is not None else None for k in ("messages","reactions","speech_seconds")}
        require(p.get("excluded",False) in (True,False),"excluded must be boolean")
        candidates=aliases.get(normalized(name),set())
        sid=explicit.get(aid) or (next(iter(candidates)) if len(candidates)==1 else None)
        merged=[]
        for a,b in sorted(intervals):
            if merged and a<merged[-1][1]: merged[-1]=(merged[-1][0],max(merged[-1][1],b))
            else: merged.append((a,b))
        accounts[aid]={"name":name,"intervals":merged,"connection_count":len(intervals),"metrics":metrics,"excluded":p.get("excluded",False)}
        if p.get("excluded"): continue
        if sid: groups[sid].append(aid)
        else: unknown.append(aid)
    # Camera duration is supplied per student, already deduplicated across accounts.
    camera_by_student={}
    for item in totals:
        sid=text(item.get("student_id"),"camera_totals.student_id")
        require(sid in students,"camera_totals: unknown student_id")
        require(sid not in camera_by_student,"duplicate camera total for student")
        on=integer(item.get("camera_seconds"),"camera_seconds",0,duration)
        unclear=integer(item.get("camera_unknown_seconds",0),"camera_unknown_seconds",0,duration)
        require(on+unclear<=duration,"camera total exceeds seminar duration")
        camera_by_student[sid]=(on,unclear)

    def result(sid,name,aids,unidentified=False):
        intervals=sorted(x for aid in aids for x in accounts[aid]["intervals"])
        union=[]
        for start,end in intervals:
            if union and start<=union[-1][1]:
                union[-1]=(union[-1][0],max(end,union[-1][1]))
            else:
                union.append((start,end))
        attendance=sum(end-start for start,end in union)
        supplied=sid in camera_by_student
        if supplied:
            on,unclear=camera_by_student[sid]
            require(on+unclear<=attendance,f"camera total exceeds attendance for student {sid}")
        else:
            on,unclear=0,attendance
        off=attendance-on-unclear
        upper=on+unclear
        policy=student_thresholds.get(sid,thresholds)
        pmin=policy["presence_percent"];cmin=policy["camera_percent"]
        eligible=attendance*100>=duration*pmin
        reasons=[]
        if not attendance: code=4
        elif eligible and on*100>=duration*cmin and (supplied or cmin==0): code=1
        elif on>0: code=2
        else: code=3
        if attendance and not supplied: reasons.append("camera_total_missing")
        elif attendance and unclear and not on: reasons.append("camera_state_unknown")
        if eligible and on*100<duration*cmin<=upper*100: reasons.append("camera_threshold_uncertain")
        if aids and attendance==0: reasons.append("account_found_without_in_seminar_connection")
        if not aids: reasons.append("not_in_statistics")
        status,label_color=LABELS[code]
        return {"student_id":sid,"name":name,"account_ids":aids,"status_code":None if unidentified else code,
                "status":None if unidentified else status,"color":None if unidentified else label_color,
                "attendance_seconds":attendance,"camera_seconds":on if supplied or not attendance else None,"camera_off_seconds":off if supplied or not attendance else None,
                "camera_unknown_seconds":unclear,"camera_max_seconds":upper,
                "connections":sum(accounts[a]["connection_count"] for a in aids),
                "messages":None if any(accounts[a]["metrics"]["messages"] is None for a in aids) else sum(accounts[a]["metrics"]["messages"] for a in aids),
                "reactions":None if any(accounts[a]["metrics"]["reactions"] is None for a in aids) else sum(accounts[a]["metrics"]["reactions"] for a in aids),
                "speech_seconds":None if any(accounts[a]["metrics"]["speech_seconds"] is None for a in aids) else sum(accounts[a]["metrics"]["speech_seconds"] for a in aids),
                "thresholds":dict(policy),"needs_review":any(x!="not_in_statistics" for x in reasons),"review_reasons":reasons}
    results=[result(sid,name,groups[sid]) for sid,name in students.items()]
    return {"seminar_id":seminar,"rules_version":VERSION,"duration_seconds":duration,"students":results,
            "unidentified":[result(None,accounts[a]["name"],[a],True) for a in unknown],
            "summary":{str(i):sum(r["status_code"]==i for r in results) for i in LABELS},
            "needs_review":sum(r["needs_review"] for r in results),"camera_totals_received":len(camera_by_student),"thresholds":dict(thresholds)}
