"""Small authenticated REST service, SQLite persistence, standard-library only."""
import hashlib, hmac, json, os, re, sqlite3, base64, tempfile, pathlib
import settings
import groups
import security
import ssl, ipaddress, threading, time
import zipfile
from contextlib import contextmanager
from converter import convert
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from engine import calculate, VERSION, require, integer, text
from exporter import build_xlsx
from urllib.parse import urlsplit, parse_qs, unquote

DB=os.environ.get("ATTENDANCE_DB","attendance.sqlite3")
KEY=os.environ.get("ATTENDANCE_API_KEY","")
KEY_FILE=os.environ.get("ATTENDANCE_API_KEY_FILE")
if KEY_FILE: KEY=pathlib.Path(KEY_FILE).read_text().strip()
LIMITER=security.AuthLimiter()
ORIGIN=os.environ.get("ATTENDANCE_PUBLIC_ORIGIN","")
BOOTSTRAP=os.environ.pop("ATTENDANCE_LOCAL_LOGIN","")
BOOTSTRAP_EXPIRY=time.monotonic()+120
BOOTSTRAP_LOCK=threading.Lock()

@contextmanager
def database():
    security.secure_database(DB)
    db=sqlite3.connect(DB,timeout=15)
    db.execute("PRAGMA secure_delete=ON")
    db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, result TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS seminar_inputs (id TEXT PRIMARY KEY, seminar_id TEXT NOT NULL, statistics TEXT, cameras TEXT)")
    settings.init(db)
    groups.init(db)
    try:
        with db: yield db
    finally: db.close()

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup();self.connection.settimeout(20)
    def end_headers(self):
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Permissions-Policy","camera=(), microphone=(), geolocation=()")
        if ORIGIN.startswith("https://"):self.send_header("Strict-Transport-Security","max-age=31536000")
        super().end_headers()
    def log_message(self,*args):
        pass # do not log sensitive data
    def reply(self, code, body):
        raw=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(raw)
    def xlsx(self, results):
        raw=build_xlsx(results)
        self.send_response(200)
        self.send_header("Content-Type","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition",'attachment; filename="attendance.xlsx"')
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.end_headers();self.wfile.write(raw)
    def authenticated(self):
        origin=self.headers.get("Origin")
        expected=ORIGIN or ("http://"+self.headers.get("Host",""))
        if origin and origin!=expected:
            self.reply(403,{"error":"origin_not_allowed"});return False
        valid=bool(KEY) and hmac.compare_digest(self.headers.get("Authorization","").encode(),("Bearer "+KEY).encode())
        if not LIMITER.allow(self.client_address[0],valid):
            self.reply(429,{"error":"too_many_requests"});return False
        if not valid:
            self.reply(401,{"error":"unauthorized"})
            return False
        return True
    def body(self):
        require(self.headers.get("Content-Type","").split(";")[0].strip()=="application/json","application/json required")
        length=int(self.headers.get("Content-Length","0"));require(0<length<=20_000_000,"JSON body size limit 20 MB")
        return json.loads(self.rfile.read(length))
    def excel_file(self,data,field):
        return security.excel_bytes(data,field)
    def do_PUT(self):
        if not self.authenticated():return
        try:
            path=urlsplit(self.path).path;data=self.body()
            m=re.fullmatch(r"/v1/seminars/([a-f0-9]{32})(?:/students/([^/]+))?/(settings|override)",path)
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                gm=re.fullmatch(r"/v1/groups/([^/]+)/students/([^/]+)",path)
                if gm:
                    g,sid=map(unquote,gm.groups());result={"student":groups.write_student(db,g,data,sid)}
                elif path=="/v1/settings":
                    settings.set_policy(db,"","",data)
                    for (job,) in db.execute("SELECT id FROM seminar_inputs").fetchall():settings.recalculate(db,job)
                    result={"status":"updated","thresholds":settings.policy(db)}
                elif m:
                    job,sid,kind=m.groups();sid=unquote(sid or "")
                    if sid:settings.check_student(db,job,sid)
                    else:require(db.execute("SELECT 1 FROM seminar_inputs WHERE id=?",(job,)).fetchone() is not None,"unknown job")
                    if kind=="override":
                        require(bool(sid),"student_id required");settings.set_override(db,job,sid,data)
                    else:settings.set_policy(db,job,sid,data)
                    r=settings.recalculate(db,job);result={"status":"updated","result":r}
                else:return self.reply(404,{"error":"not_found"})
            self.reply(200,result)
        except (ValueError,TypeError,KeyError,AttributeError) as e:self.reply(422,{"error":"invalid_input","detail":str(e)})
        except sqlite3.Error:self.reply(503,{"error":"storage_unavailable"})
    def do_POST(self):
        if self.path=="/v1/local-login":
            global BOOTSTRAP
            expected="http://127.0.0.1:"+str(self.server.server_port)
            if self.headers.get("Origin")!=expected or self.headers.get("Host")!=expected[7:]:
                return self.reply(403,{"error":"origin_not_allowed"})
            try:
                data=self.body()
                token=data.get("token","")
                with BOOTSTRAP_LOCK:
                    if not isinstance(token,str) or not BOOTSTRAP or time.monotonic()>BOOTSTRAP_EXPIRY or not hmac.compare_digest(token.encode(),BOOTSTRAP.encode()):
                        return self.reply(401,{"error":"login_expired"})
                    BOOTSTRAP=""
                return self.reply(200,{"key":KEY})
            except (ValueError,TypeError,AttributeError):
                return self.reply(422,{"error":"invalid_input"})
        if not self.authenticated(): return
        routes={"/v1/seminars/statistics":"statistics","/v1/seminars/cameras":"cameras"}
        kind=routes.get(self.path)
        group_match=re.fullmatch(r"/v1/groups/([^/]+)/students",self.path)
        if self.path in ("/v1/groups","/v1/groups/import") or group_match:
            try:
                data=self.body()
                if self.path=="/v1/groups/import":
                    g=groups.group_id(data.get("group"))
                    with self.excel_file(data,"roster") as stream:rows=groups.import_roster(stream)
                    with database() as db:
                        db.execute("BEGIN IMMEDIATE");records=groups.import_group(db,g,rows)
                    return self.reply(201,{"group":g,"students":records})
                with database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if group_match:return_data={"student":groups.write_student(db,unquote(group_match[1]),data)}
                    else:return_data={"group":groups.create(db,data.get("group"))}
                return self.reply(201,return_data)
            except (ValueError,TypeError,KeyError,AttributeError,zipfile.BadZipFile) as e:return self.reply(422,{"error":"invalid_group","detail":str(e)})
            except sqlite3.Error:return self.reply(503,{"error":"storage_unavailable"})
        if self.path=="/v1/convert":
            try:
                data=self.body();group=groups.group_id(data.get("group"))
                with self.excel_file(data,"statistics") as path:
                    if "roster" in data: # legacy API compatibility only
                        with self.excel_file(data,"roster") as old:converted,report=convert(path,old,group)
                    else:
                        from openpyxl import load_workbook
                        from converter import date_time
                        w=load_workbook(path,read_only=True,data_only=True)
                        try: day=date_time(dict(w["Информация"].values)["Время старта мероприятия"]).date().isoformat()
                        finally:w.close()
                        seminar_id=group+"-"+day
                        with database() as db:
                            previous=db.execute("SELECT statistics FROM seminar_inputs WHERE seminar_id=? AND statistics IS NOT NULL ORDER BY id LIMIT 1",(seminar_id,)).fetchone()
                            roster=json.loads(previous[0])["students"] if previous else groups.active_roster(db,group)
                        converted,report=convert(path,None,group,saved_roster=roster)
                return self.reply(200,{"statistics":converted,"report":report})
            except Exception as e:return self.reply(422,{"error":"conversion_failed","detail":str(e)})
        if not kind: return self.reply(404,{"error":"not_found"})
        try:
            if self.headers.get("Content-Type","").split(";")[0].strip()!="application/json":
                return self.reply(415,{"error":"application/json required"})
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=5_000_000: return self.reply(413,{"error":"JSON body limit: 5 MB"})
            data=json.loads(self.rfile.read(length))
            require(isinstance(data,dict),"JSON must be an object")
            seminar_id=text(data.get("seminar_id"),"seminar_id")
            if kind=="statistics":
                require(set(data)=={"seminar_id","duration_seconds","students","participants"},"statistics JSON requires seminar_id, duration_seconds, students, participants")
                security.validate_statistics(data)
                calculate(data) # validate independently
            else:
                require(set(data)=={"seminar_id","camera_totals"},"cameras JSON requires seminar_id and camera_totals")
                security.validate_cameras(data)
                totals=data["camera_totals"]
                require(isinstance(totals,list) and len(totals)<=2000,"camera_totals: expected array, max 2000")
                seen=set()
                for item in totals:
                    require(isinstance(item,dict),"camera total must be object")
                    sid=text(item.get("student_id"),"student_id")
                    require(sid not in seen,"duplicate camera total for student")
                    seen.add(sid)
                    on=integer(item.get("camera_seconds"),"camera_seconds",0,86400)
                    unknown=integer(item.get("camera_unknown_seconds",0),"camera_unknown_seconds",0,86400)
                    require(on+unknown<=86400,"camera total exceeds maximum seminar duration")
            data["seminar_id"]=seminar_id
            canonical=json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)
            job=hashlib.sha256((VERSION+"\n"+seminar_id).encode()).hexdigest()[:32]
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT OR IGNORE INTO seminar_inputs (id,seminar_id) VALUES (?,?)",(job,seminar_id))
                db.execute("UPDATE seminar_inputs SET "+kind+"=? WHERE id=?",(canonical,job))
                stats,cameras=db.execute("SELECT statistics,cameras FROM seminar_inputs WHERE id=?",(job,)).fetchone()
                receipt={"job_id":job,"seminar_id":seminar_id,"received":{"statistics":stats is not None,"cameras":cameras is not None},"result_url":"/v1/seminars/"+job}
                if stats is not None and cameras is not None:
                    result=settings.recalculate(db,job)
                    receipt.update(status="completed",summary=result["summary"],needs_review=result["needs_review"],excel_url="/v1/seminars/"+job+"/attendance.xlsx")
                    code=200
                else:
                    receipt.update(status="waiting_for_cameras" if stats is not None else "waiting_for_statistics")
                    code=202
            self.reply(code,receipt)
        except (ValueError,TypeError,KeyError,AttributeError) as e:
            self.reply(422,{"error":"invalid_input","detail":str(e)})
        except sqlite3.Error:
            self.reply(503,{"error":"storage_unavailable"})
    def do_GET(self):
        if self.path=="/health": return self.reply(200,{"status":"ok"})
        if self.path=="/":
            raw=pathlib.Path(__file__).with_name("index.html").read_bytes()
            self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'");self.end_headers();self.wfile.write(raw);return
        if not self.authenticated(): return
        url=urlsplit(self.path)
        if url.path=="/v1/groups":
            with database() as db:return self.reply(200,{"groups":groups.list_groups(db)})
        gm=re.fullmatch(r"/v1/groups/([^/]+)/students",url.path)
        if gm:
            try:
                with database() as db:return self.reply(200,{"students":groups.students(db,unquote(gm[1]))})
            except ValueError as e:return self.reply(404,{"error":"unknown_group","detail":str(e)})
        if url.path=="/v1/settings":
            with database() as db:return self.reply(200,{"thresholds":settings.policy(db)})
        if url.path=="/v1/seminars":
            with database() as db:
                rows=db.execute("SELECT id,seminar_id,statistics IS NOT NULL,cameras IS NOT NULL FROM seminar_inputs ORDER BY seminar_id").fetchall()
            return self.reply(200,{"seminars":[{"job_id":j,"seminar_id":s,"statistics":bool(a),"cameras":bool(b)} for j,s,a,b in rows]})
        roster_match=re.fullmatch(r"/v1/seminars/([a-f0-9]{32})/roster",url.path)
        if roster_match:
            try:
                with database() as db:
                    j=roster_match[1];roster=settings.roster(db,j)
                    source=json.loads(db.execute("SELECT statistics FROM seminar_inputs WHERE id=?",(j,)).fetchone()[0])
                    preview=calculate(source)
                    return self.reply(200,{"students":roster,"thresholds":settings.policy(db,j),"student_thresholds":{r["student_id"]:settings.policy(db,j,r["student_id"]) for r in roster},"presence":{r["student_id"]:r["attendance_seconds"] for r in preview["students"]}})
            except ValueError as e:return self.reply(422,{"error":"not_ready","detail":str(e)})
        report=re.fullmatch(r"/v1/seminars/([a-f0-9]{32})/attendance.xlsx",url.path)
        if report or url.path=="/v1/reports/attendance.xlsx":
            ids=[report[1]] if report else parse_qs(url.query).get("job_id",[])
            if not 1<=len(ids)<=50 or len(ids)!=len(set(ids)) or any(not re.fullmatch(r"[a-f0-9]{32}",x) for x in ids):
                return self.reply(422,{"error":"invalid_job_ids"})
            try:
                results=[]
                with database() as db:
                    for job in ids:
                        row=db.execute("SELECT result FROM jobs WHERE id=?",(job,)).fetchone()
                        if not row:
                            pending=db.execute("SELECT 1 FROM seminar_inputs WHERE id=?",(job,)).fetchone()
                            return self.reply(202 if pending else 404,{"error":"not_ready" if pending else "not_found","job_id":job})
                        results.append(json.loads(row[0]))
                return self.xlsx(results)
            except sqlite3.Error:
                return self.reply(503,{"error":"storage_unavailable"})
        m=re.fullmatch(r"/v1/seminars/([a-f0-9]{32})",self.path)
        if not m: return self.reply(404,{"error":"not_found"})
        try:
            with database() as db:
                row=db.execute("SELECT result FROM jobs WHERE id=?",(m[1],)).fetchone()
                pending=db.execute("SELECT seminar_id,statistics IS NOT NULL,cameras IS NOT NULL FROM seminar_inputs WHERE id=?",(m[1],)).fetchone()
            if row:
                self.reply(200,{"job_id":m[1],"status":"completed","result":json.loads(row[0])})
            elif pending:
                self.reply(202,{"job_id":m[1],"seminar_id":pending[0],"status":"waiting_for_cameras" if pending[1] else "waiting_for_statistics","received":{"statistics":bool(pending[1]),"cameras":bool(pending[2])}})
            else:
                self.reply(404,{"error":"not_found"})
        except sqlite3.Error:
            self.reply(503,{"error":"storage_unavailable"})

class PrivateServer(ThreadingHTTPServer):
    def handle_error(self,request,client_address):
        # Do not print exceptions, URLs, or request bodies containing personal data.
        pass

if __name__=="__main__":
    os.umask(0o077)
    if len(KEY)<32:raise SystemExit("Set a random ATTENDANCE_API_KEY (at least 32 characters) or ATTENDANCE_API_KEY_FILE")
    host=os.environ.get("HOST","127.0.0.1")
    if host!="127.0.0.1":
        raise SystemExit("Local-only mode: HOST must be 127.0.0.1")
    if ORIGIN and ORIGIN!=f"http://127.0.0.1:{os.environ.get('PORT','8000')}":
        raise SystemExit("Local-only mode: external origin prohibited")
    with database():pass
    server=PrivateServer((host,int(os.environ.get("PORT","8000"))),Handler)
    server.serve_forever()
