import unittest, tempfile, pathlib, datetime
from openpyxl import Workbook
from converter import convert
from engine import calculate

class TestConverter(unittest.TestCase):
    def test_workbook(self):
        with tempfile.TemporaryDirectory() as t:
            d=pathlib.Path(t)
            w=Workbook(); s=w.active;s.title="Сводная";s.cell(9,2,"Тестов Альфа Тестович");s.cell(10,2,"Примеров Бета Примерович")
            w.save(d/"roster.xlsx")
            w=Workbook();s=w.active;s.title="Информация"
            s.append(["Время старта мероприятия","2000-01-01 13:00:00"]);s.append(["Время завершения мероприятия","2000-01-01 13:05:00"])
            s=w.create_sheet("Участники")
            s.append(["User ID","Имя","Фамилия","Email","Имя в чате","Роль","Дата регистрации","Время входа (первый)","Время выхода (последний)","Кол-во сообщений","Количество отправленных эмодзи реакций","Сколько времени говорил, чч:мм:сс"])
            s.append([123,"Альфа","Тестов","not-transmitted@example.test","Альфа Тестов","Участник","2000-01-01 13:00:01","2000-01-01 13:00","2000-01-01 13:05",2,3,"Нет информации"])
            s=w.create_sheet("Сеансы входов");s.append(["Имя","Фамилия","Email","Имя в чате","Дата регистрации","Время входа","Время выхода","Процент от общего времени"])
            s.append(["Альфа","Тестов","not-transmitted@example.test","Альфа Тестов","2000-01-01 13:00:01","13:00","13:05","100%"])
            w.save(d/"export.xlsx")
            data,report=convert(d/"export.xlsx",d/"roster.xlsx","DEMO")
            self.assertNotIn("not-transmitted@example.test",str(data))
            self.assertEqual(report["present_students"],1)
            self.assertEqual(data["participants"][0]["connections"],[[0,300]])
            self.assertIsNone(data["participants"][0]["speech_seconds"])
            student=data["students"][0];data["camera_totals"]=[{"student_id":student["student_id"],"camera_seconds":180}]
            r=calculate(data);self.assertEqual(r["summary"],{"1":1,"2":0,"3":0,"4":1})
if __name__=="__main__":unittest.main()
