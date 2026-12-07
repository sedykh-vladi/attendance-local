import json, os, subprocess, tempfile, time, unittest, urllib.request, urllib.error, socket, sys

class TestAPI(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0)); port=s.getsockname()[1]
        self.base=f"http://127.0.0.1:{port}"
        self.proc=subprocess.Popen([sys.executable,"server.py"],env=dict(os.environ,ATTENDANCE_DB=self.temp.name+"/test.sqlite",ATTENDANCE_API_KEY="test-key-0123456789abcdef0123456789",PORT=str(port)))
        self.addCleanup(self.stop)
        for _ in range(60):
            try: urllib.request.urlopen(self.base+"/health",timeout=1).close();break
            except OSError: time.sleep(.05)
        else: self.fail("server failed to start")
        self.stats={'seminar_id': 'demo-2000-01-01', 'duration_seconds': 300, 'students': [{'student_id': 's1', 'name': 'Студент Один', 'account_ids': ['a1']}, {'student_id': 's2', 'name': 'Студент Два'}, {'student_id': 's3', 'name': 'Студент Три'}, {'student_id': 's4', 'name': 'Студент Четыре'}], 'participants': [{'account_id': 'a1', 'name': 'Гость', 'connections': [[0, 300]], 'messages': 2}, {'account_id': 'a2', 'name': 'Студент Два', 'connections': [[0, 300]]}, {'account_id': 'a3', 'name': 'Студент Три', 'connections': [[0, 300]]}]}
        self.cam={'seminar_id': 'demo-2000-01-01', 'camera_totals': [{'student_id': 's1', 'camera_seconds': 240}, {'student_id': 's2', 'camera_seconds': 60}, {'student_id': 's3', 'camera_seconds': 0}]}
    def stop(self):
        self.proc.terminate();self.proc.wait(timeout=5)
    def req(self,path,data=None):
        req=urllib.request.Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers={"Authorization":"Bearer test-key-0123456789abcdef0123456789","Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=5) as r:return r.status,json.load(r)
        except urllib.error.HTTPError as e:return e.code,json.load(e)
    def test_both_orders_and_updates(self):
        for reverse in (False,True):
            self.stats["seminar_id"]=self.cam["seminar_id"]=str(reverse)
            first,second=([("cameras",self.cam),("statistics",self.stats)] if reverse else [("statistics",self.stats),("cameras",self.cam)])
            code,a=self.req("/v1/seminars/"+first[0],first[1]);self.assertEqual(code,202)
            self.assertEqual(self.req(a["result_url"])[0],202)
            code,b=self.req("/v1/seminars/"+second[0],second[1]);self.assertEqual(code,200)
            self.assertEqual(a["job_id"],b["job_id"])
            self.assertEqual(self.req(b["result_url"])[1]["result"]["summary"],dict.fromkeys("1234",1))
            self.assertEqual(self.req("/v1/seminars/"+second[0],second[1])[1],b)
        bad=dict(self.cam,camera_totals=[{"student_id":"s1","camera_seconds":9999}])
        self.assertEqual(self.req("/v1/seminars/cameras",bad)[0],422)
        self.assertEqual(self.req(b["result_url"])[1]["result"]["summary"],dict.fromkeys("1234",1))
    def test_excel_download(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from engine import LABELS
        jobs=[]
        for seminar in ("demo-one","demo-two"):
            self.stats["seminar_id"]=self.cam["seminar_id"]=seminar
            _,a=self.req("/v1/seminars/statistics",self.stats)
            self.assertEqual(self.req(a["result_url"]+"/attendance.xlsx")[0],202)
            _,b=self.req("/v1/seminars/cameras",self.cam)
            jobs.append(b["job_id"])
        def download(path):
            req=urllib.request.Request(self.base+path,headers={"Authorization":"Bearer test-key-0123456789abcdef0123456789"})
            with urllib.request.urlopen(req,timeout=5) as r:
                self.assertEqual(r.status,200)
                self.assertEqual(r.headers["Content-Type"],"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.assertIn("attachment",r.headers["Content-Disposition"])
                return load_workbook(BytesIO(r.read()),data_only=True)
        w=download(b["excel_url"])
        self.assertEqual(w.sheetnames,["Сводная","Семинар 01"])
        cells=[w["Сводная"].cell(i,2) for i in range(4,8)]
        self.assertEqual({c.value:c.fill.fgColor.rgb[-6:] for c in cells},{label:color[1:] for label,color in LABELS.values()})
        self.assertEqual(w["Семинар 01"]["C5"].number_format,"[h]:mm:ss")
        w.close()
        w=download("/v1/reports/attendance.xlsx?job_id="+jobs[0]+"&job_id="+jobs[1])
        self.assertEqual(w.sheetnames,["Сводная","Семинар 01","Семинар 02"])
        self.assertEqual(w["Сводная"].max_column,3)
        self.assertEqual(w["Сводная"].max_row,7)
        w.close()
        self.assertEqual(self.req("/v1/reports/attendance.xlsx?job_id="+"0"*32)[0],404)
        self.assertEqual(self.req("/v1/reports/attendance.xlsx")[0],422)
    def test_teacher_workflow(self):
        from io import BytesIO
        from openpyxl import load_workbook
        code,a=self.req("/v1/seminars/statistics",self.stats);self.assertEqual(code,202)
        _,b=self.req("/v1/seminars/cameras",self.cam);job=b["job_id"];path="/v1/seminars/"+job
        def put(path,data):
            req=urllib.request.Request(self.base+path,data=json.dumps(data).encode(),method="PUT",headers={"Authorization":"Bearer test-key-0123456789abcdef0123456789","Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=5) as r:return json.load(r)
        def actual(sid):
            return next(x for x in self.req(path)[1]["result"]["students"] if x["student_id"]==sid)
        self.assertEqual(actual("s2")["status_code"],2)
        put("/v1/settings",{"presence_percent":75,"camera_percent":20})
        self.assertEqual(actual("s2")["status_code"],1)
        put(path+"/settings",{"presence_percent":75,"camera_percent":60})
        self.assertEqual(actual("s2")["status_code"],2)
        put(path+"/students/s2/settings",{"presence_percent":75,"camera_percent":20})
        self.assertEqual(actual("s2")["status_code"],1)
        put(path+"/students/s2/settings",None)
        self.assertEqual(actual("s2")["status_code"],2)
        put(path+"/students/s2/override",{"status_code":1,"reason":"Согласованное исключение"})
        self.assertEqual(actual("s2")["automatic_status_code"],2)
        self.assertEqual(actual("s2")["status_code"],1)
        self.req("/v1/seminars/cameras",self.cam)
        self.assertEqual(actual("s2")["override"]["reason"],"Согласованное исключение")
        req=urllib.request.Request(self.base+path+"/attendance.xlsx",headers={"Authorization":"Bearer test-key-0123456789abcdef0123456789"})
        with urllib.request.urlopen(req) as r:w=load_workbook(BytesIO(r.read()))
        self.assertTrue(any("вручную" in str(c.value) for c in w["Сводная"]["B"]));w.close()
        put(path+"/students/s2/override",None)
        self.assertEqual(actual("s2")["status_code"],2)
        self.assertEqual(self.req("/v1/seminars")[1]["seminars"][0]["job_id"],job)
        self.assertEqual(len(self.req(path+"/roster")[1]["students"]),4)
        with urllib.request.urlopen(self.base+"/") as r:self.assertIn(b"Attendance",r.read())
    def test_group_registry_and_historical_snapshot(self):
        import base64
        from io import BytesIO
        from openpyxl import Workbook
        def encoded(w):
            b=BytesIO();w.save(b);return base64.b64encode(b.getvalue()).decode()
        w=Workbook();w.active.append(["ФИО","ID аккаунтов"]);w.active.append(["Тестов Альфа","123"]);w.active.append(["Примеров Бета","456"])
        code,group=self.req("/v1/groups/import",{"group":"DEMO","roster":encoded(w)})
        self.assertEqual(code,201);self.assertEqual(len(group["students"]),2)
        self.assertEqual(self.req("/v1/groups")[1]["groups"][0]["active_count"],2)
        def stats(day):
            w=Workbook();s=w.active;s.title="Информация"
            s.append(["Время старта мероприятия",day+" 13:00:00"]);s.append(["Время завершения мероприятия",day+" 13:05:00"])
            s=w.create_sheet("Участники");s.append(["User ID","Имя","Фамилия","Email","Имя в чате","Роль","Дата регистрации","Время входа (первый)","Время выхода (последний)","Кол-во сообщений","Количество отправленных эмодзи реакций","Сколько времени говорил, чч:мм:сс"])
            s.append([123,"Альфа","Тестов","sample@example.test","Альфа Тестов","Участник",day+" 13:00:01",day+" 13:00",day+" 13:05",0,0,"00:00:00"])
            s=w.create_sheet("Сеансы входов");s.append(["Имя","Фамилия","Email","Имя в чате","Дата регистрации","Время входа","Время выхода","Процент от общего времени"])
            s.append(["Альфа","Тестов","sample@example.test","Альфа Тестов",day+" 13:00:01","13:00","13:05","100%"])
            return encoded(w)
        code,converted=self.req("/v1/convert",{"group":"DEMO","statistics":stats("2000-01-01")})
        self.assertEqual(code,200);data=converted["statistics"];self.assertEqual(len(data["students"]),2)
        self.assertEqual(self.req("/v1/seminars/statistics",data)[0],202)
        student=next(x for x in group["students"] if x["name"]=="Примеров Бета")
        student["active"]=False
        req=urllib.request.Request(self.base+"/v1/groups/DEMO/students/"+student["student_id"],data=json.dumps(student).encode(),method="PUT",headers={"Authorization":"Bearer test-key-0123456789abcdef0123456789","Content-Type":"application/json"})
        with urllib.request.urlopen(req) as r:self.assertEqual(r.status,200)
        self.assertEqual(self.req("/v1/groups")[1]["groups"][0]["active_count"],1)
        self.assertEqual(len(self.req("/v1/convert",{"group":"DEMO","statistics":stats("2000-01-01")})[1]["statistics"]["students"]),2)
        self.assertEqual(len(self.req("/v1/convert",{"group":"DEMO","statistics":stats("2000-01-08")})[1]["statistics"]["students"]),1)
    def test_privacy_guards(self):
        import sqlite3, stat
        for path in ["/v1/groups","/v1/seminars","/v1/settings","/v1/reports/attendance.xlsx","/v1/seminars/"+"0"*32+"/attendance.xlsx"]:
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(self.base+path)
            self.assertEqual(e.exception.code,401)
        bad=dict(self.stats,participants=[dict(self.stats["participants"][0],email="private@example.test",ip="192.0.2.1")])
        self.assertEqual(self.req("/v1/seminars/statistics",bad)[0],422)
        with sqlite3.connect(self.temp.name+"/test.sqlite") as db:self.assertEqual(db.execute("SELECT count(*) FROM seminar_inputs").fetchone()[0],0)
        self.assertEqual(stat.S_IMODE(os.stat(self.temp.name+"/test.sqlite").st_mode),0o600)
        req=urllib.request.Request(self.base+"/v1/groups",headers={"Authorization":"Bearer test-key-0123456789abcdef0123456789","Origin":"https://untrusted.example"})
        with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
        self.assertEqual(e.exception.code,403)
        for i in range(10):
            try:urllib.request.urlopen(self.base+"/v1/groups")
            except urllib.error.HTTPError as e:code=e.code
        self.assertEqual(code,429)
        self.assertEqual(self.req("/v1/groups")[0],200)
if __name__=="__main__":unittest.main()
