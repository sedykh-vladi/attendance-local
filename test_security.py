import unittest,base64,zipfile,io
from security import excel_bytes
from exporter import build_xlsx
from engine import calculate
from openpyxl import load_workbook
class TestSecurity(unittest.TestCase):
    def test_xlsx_xml_and_macro_rejection(self):
        for bad in ("xl/vbaProject.bin","xl/externalLinks/externalLink1.xml","xl/worksheets/sheet1.xml"):
            b=io.BytesIO()
            with zipfile.ZipFile(b,"w") as z:
                z.writestr("[Content_Types].xml","<Types/>");z.writestr("xl/workbook.xml","<workbook/>");z.writestr(bad,"<!DOCTYPE x [<!ENTITY e 'secret'>]><x>&e;</x>")
            with self.assertRaises(ValueError):excel_bytes({"file":base64.b64encode(b.getvalue()).decode()},"file")
    def test_formula_injection(self):
        d={"seminar_id":"=1+1","duration_seconds":60,"students":[{"student_id":"s","name":"=2+2"}],"participants":[]}
        w=load_workbook(io.BytesIO(build_xlsx([calculate(d)])),data_only=False)
        self.assertEqual(w["Сводная"]["B3"].data_type,"s")
        self.assertEqual(w["Сводная"]["A4"].data_type,"s")
        self.assertEqual(w["Сводная"]["B3"].value,"=1+1")
        w.close()
if __name__=="__main__":unittest.main()
