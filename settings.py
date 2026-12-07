"""Persist teacher policy and manual overrides separately from source data."""
import json, datetime
from engine import calculate, LABELS, require, integer, text

DEFAULT={"presence_percent":75,"camera_percent":60}

def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS policies (job_id TEXT NOT NULL, student_id TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(job_id,student_id))")
    db.execute("CREATE TABLE IF NOT EXISTS overrides (job_id TEXT NOT NULL, student_id TEXT NOT NULL, code INTEGER NOT NULL, reason TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(job_id,student_id))")
    db.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, job_id TEXT, student_id TEXT, action TEXT, payload TEXT, updated_at TEXT)")

def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def audit(db,job,sid,action,payload):
    db.execute("INSERT INTO audit(job_id,student_id,action,payload,updated_at) VALUES(?,?,?,?,?)",(job,sid,action,json.dumps(payload,ensure_ascii=False),now()))
def policy(db,job="",sid=""):
    row=db.execute("SELECT value FROM policies WHERE job_id=? AND student_id=?",(job,sid)).fetchone()
    if row:return json.loads(row[0])
    if sid:return policy(db,job)
    if job:return policy(db)
    return dict(DEFAULT)
def set_policy(db,job,sid,data):
    if data is None:
        db.execute("DELETE FROM policies WHERE job_id=? AND student_id=?",(job,sid))
    else:
        require(isinstance(data,dict) and set(data)==set(DEFAULT),"two percentages required")
        data={k:integer(data[k],k,0,100) for k in DEFAULT}
        db.execute("INSERT OR REPLACE INTO policies VALUES(?,?,?)",(job,sid,json.dumps(data)))
    audit(db,job,sid,"policy",data)
def roster(db,job):
    row=db.execute("SELECT statistics FROM seminar_inputs WHERE id=?",(job,)).fetchone()
    require(row is not None,"unknown job")
    require(row[0] is not None,"statistics not uploaded")
    return json.loads(row[0])["students"]
def check_student(db,job,sid):require(any(s["student_id"]==sid for s in roster(db,job)),"unknown student")
def set_override(db,job,sid,data):
    check_student(db,job,sid)
    if data is None:
        db.execute("DELETE FROM overrides WHERE job_id=? AND student_id=?",(job,sid))
    else:
        require(isinstance(data,dict) and set(data)=={"status_code","reason"},"status_code and reason required")
        code=integer(data["status_code"],"status_code",1,4);reason=text(data["reason"],"reason")
        db.execute("INSERT OR REPLACE INTO overrides VALUES(?,?,?,?,?)",(job,sid,code,reason,now()))
    audit(db,job,sid,"override",data)
def recalculate(db,job):
    row=db.execute("SELECT statistics,cameras FROM seminar_inputs WHERE id=?",(job,)).fetchone()
    require(row is not None,"unknown job")
    stats,cameras=row
    if stats is None or cameras is None:return None
    data=json.loads(stats);data["camera_totals"]=json.loads(cameras)["camera_totals"]
    result=calculate(data,policy(db,job),{s["student_id"]:policy(db,job,s["student_id"]) for s in data["students"]})
    overrides={sid:{"status_code":code,"reason":reason,"updated_at":updated} for sid,code,reason,updated in db.execute("SELECT student_id,code,reason,updated_at FROM overrides WHERE job_id=?",(job,))}
    for r in result["students"]:
        r["automatic_status_code"]=r["status_code"];r["automatic_status"]=r["status"];r["override"]=overrides.get(r["student_id"])
        if r["override"]:
            code=r["override"]["status_code"];r["status_code"]=code;r["status"],r["color"]=LABELS[code]
    result["summary"]={str(i):sum(r["status_code"]==i for r in result["students"]) for i in LABELS}
    db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)",(job,json.dumps(result,ensure_ascii=False)))
    return result
