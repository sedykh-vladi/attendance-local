import json, unittest
from engine import calculate

class TestAttendance(unittest.TestCase):
    def test_demo(self):
        r=calculate({'seminar_id': 'demo-2000-01-01', 'duration_seconds': 300, 'students': [{'student_id': 's1', 'name': 'Студент Один', 'account_ids': ['a1']}, {'student_id': 's2', 'name': 'Студент Два'}, {'student_id': 's3', 'name': 'Студент Три'}, {'student_id': 's4', 'name': 'Студент Четыре'}], 'participants': [{'account_id': 'a1', 'name': 'Гость', 'connections': [[0, 300]], 'messages': 2}, {'account_id': 'a2', 'name': 'Студент Два', 'connections': [[0, 300]]}, {'account_id': 'a3', 'name': 'Студент Три', 'connections': [[0, 300]]}], 'camera_totals': [{'student_id': 's1', 'camera_seconds': 240}, {'student_id': 's2', 'camera_seconds': 60}, {'student_id': 's3', 'camera_seconds': 0}]})
        self.assertEqual(r["summary"],dict.fromkeys("1234",1))
        self.assertEqual(r["needs_review"],0)
    def test_union_and_exact_threshold(self):
        d={"seminar_id":"test","duration_seconds":300,"students":[{"student_id":"s","name":"Test Alpha","account_ids":["a","b"]}],
           "participants":[{"account_id":"a","name":"Test Alpha","connections":[[0,180]]},{"account_id":"b","name":"Guest","connections":[[120,240]]}],
           "camera_totals":[{"student_id":"s","camera_seconds":180}]}
        r=calculate(d)["students"][0]
        self.assertEqual((r["attendance_seconds"],r["camera_seconds"],r["camera_unknown_seconds"],r["status_code"]),(240,180,0,1))
    def test_missing_vs_confirmed_zero(self):
        d={"seminar_id":"x","duration_seconds":300,"students":[{"student_id":"s","name":"Test Alpha"}],"participants":[{"account_id":"a","name":"Test Alpha","connections":[[0,300]]}]}
        r=calculate(d)["students"][0]
        self.assertIsNone(r["camera_seconds"])
        self.assertTrue(r["needs_review"])
        d["camera_totals"]=[{"student_id":"s","camera_seconds":0}]
        r=calculate(d)["students"][0]
        self.assertEqual(r["camera_seconds"],0)
        self.assertFalse(r["needs_review"])
    def test_unknown_optional_and_excess(self):
        d={"seminar_id":"x","duration_seconds":300,"students":[{"student_id":"s","name":"Test Alpha"}],"participants":[{"account_id":"a","name":"Test Alpha","connections":[[0,240]]}],"camera_totals":[{"student_id":"s","camera_seconds":120,"camera_unknown_seconds":60}]}
        r=calculate(d)["students"][0]
        self.assertEqual(r["camera_max_seconds"],180)
        self.assertTrue(r["needs_review"])
        d["camera_totals"][0]["camera_seconds"]=200
        with self.assertRaises(ValueError): calculate(d)
    def test_absent_and_unidentified(self):
        r=calculate({"seminar_id":"x","duration_seconds":60,"students":[{"student_id":"x","name":"One Two"}],"participants":[{"account_id":"x","name":"Guest","connections":[[0,60]]}]})
        self.assertEqual(r["students"][0]["status_code"],4)
        self.assertIsNone(r["unidentified"][0]["status_code"])
    def test_invalid(self):
        with self.assertRaises(ValueError): calculate({"seminar_id":"x","duration_seconds":-1})
if __name__=="__main__": unittest.main()
